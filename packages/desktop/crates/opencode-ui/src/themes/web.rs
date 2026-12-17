//! Lazy `wasm32` loader for `themes.json` (~332 KiB).
//!
//! Frame 1 paints the default `oc-2` theme immediately from `palette.rs`'s embedded `theme.json`
//! plus `oc-2`'s compact overlay tokens below, while bundled non-default theme `(id, name)`
//! headers keep saved theme preferences and Settings › Appearance swatches intact. The full
//! `themes.json` catalog is fetched asynchronously on demand via an explicit state machine and
//! wakes the window once parsed.

use std::ops::Range;
use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex, PoisonError, RwLock};

use super::{AssetJson, DEFAULT, GENERATION, Head, Info, LIST, Tokens};

const THEMES_URL: &str = "themes.json";
/// Upper bound on fetched `themes.json` bytes (~332 KiB in practice).
const MAX_THEMES_JSON_BYTES: u64 = 4 * 1024 * 1024;

/// Inline default (`oc-2`) overlay tokens so Frame 1 renders exact syntax/v1 colours without
/// fetching the 332 KiB bundled theme catalog.
const DEFAULT_OC2_JSON: &str = r##"{"id":"oc-2","name":"衢江非遗 · 素宣朱印","light":{"text-stronger":"#181c1bff","text-strong":"#181c1bff","text-base":"#565d5aff","text-weak":"#727a76ff","background-stronger":"#f6f7f4ff","surface-raised-stronger-non-alpha":"#fcfdfbff","surface-raised-base-hover":"#edf0ebff","icon-base":"#656d69ff","icon-weak-base":"#b7beb9ff","icon-warning-base":"#9a7b3eff","icon-interactive-base":"#8d1414ff","syntax-comment":"#656d69ff","syntax-string":"#2e6b52ff","syntax-keyword":"#8d1414ff","syntax-primitive":"#8d1414ff","syntax-property":"#9a7b3eff","syntax-type":"#2f5c78ff","syntax-constant":"#2f6f68ff","syntax-punctuation":"#565d5aff","syntax-operator":"#565d5aff","syntax-regexp":"#565d5aff","syntax-info":"#2f5c78ff","syntax-variable":"#181c1bff","syntax-diff-add":"#2e6b52ff","syntax-diff-delete":"#a62626ff"},"dark":{"text-stronger":"#eceee9ff","text-strong":"#eceee9ff","text-base":"#a8b0abff","text-weak":"#7b847fff","background-stronger":"#181c1bff","surface-raised-stronger-non-alpha":"#1f2423ff","surface-raised-base-hover":"#2a302eff","icon-base":"#8f9893ff","icon-weak-base":"#454d4aff","icon-warning-base":"#d8b982ff","icon-interactive-base":"#d8b982ff","syntax-comment":"#8f9893ff","syntax-string":"#7ec2a3ff","syntax-keyword":"#e07a7aff","syntax-primitive":"#e07a7aff","syntax-property":"#d8b982ff","syntax-type":"#8ab4d0ff","syntax-constant":"#7ec2b8ff","syntax-punctuation":"#a8b0abff","syntax-operator":"#a8b0abff","syntax-regexp":"#a8b0abff","syntax-info":"#8ab4d0ff","syntax-variable":"#eceee9ff","syntax-diff-add":"#7ec2a3ff","syntax-diff-delete":"#e07a7aff"}}"##;

/// Bundled non-default theme `(id, name)` headers in `themes.json` picker order so saved theme
/// preferences and the Appearance picker render immediately while tokens stay unloaded.
const BUNDLED_HEADERS: &[(&str, &str)] = &[
    ("alabaster", "Alabaster"),
    ("amoled", "AMOLED"),
    ("aura", "Aura"),
    ("ayu", "Ayu"),
    ("carbonfox", "Carbonfox"),
    ("catppuccin", "Catppuccin"),
    ("catppuccin-frappe", "Catppuccin Frappe"),
    ("catppuccin-macchiato", "Catppuccin Macchiato"),
    ("cobalt2", "Cobalt2"),
    ("cursor", "Cursor"),
    ("cyberdream", "Cyberdream"),
    ("dracula", "Dracula"),
    ("dune", "Dune"),
    ("eink", "E-Ink"),
    ("espresso", "Espresso"),
    ("everforest", "Everforest"),
    ("flexoki", "Flexoki"),
    ("github", "GitHub"),
    ("gruvbox", "Gruvbox"),
    ("kanagawa", "Kanagawa"),
    ("lucent-orng", "Lucent Orng"),
    ("material", "Material"),
    ("matrix", "Matrix"),
    ("mercury", "Mercury"),
    ("modus", "Modus"),
    ("monokai", "Monokai"),
    ("nightowl", "Night Owl"),
    ("nord", "Nord"),
    ("one-dark", "One Dark"),
    ("onedarkpro", "One Dark Pro"),
    ("orng", "Orng"),
    ("osaka-jade", "Osaka Jade"),
    ("oxocarbon", "Oxocarbon"),
    ("palenight", "Palenight"),
    ("poimandres", "Poimandres"),
    ("rosepine", "Rose Pine"),
    ("sakura", "Sakura"),
    ("shadesofpurple", "Shades of Purple"),
    ("solarized", "Solarized"),
    ("synthwave84", "Synthwave '84"),
    ("tokyonight", "Tokyonight"),
    ("vercel", "Vercel"),
    ("vesper", "Vesper"),
    ("vscode", "VS Code"),
    ("witchhazel", "Witch Hazel"),
    ("zenburn", "Zenburn"),
];

enum CatalogState {
    Unloaded,
    Loading,
    Ready(Arc<str>),
    Failed,
}

enum CatalogEvent {
    /// Passive lookup while rendering/resolving a theme id (never retries `Failed`).
    Request,
    /// Explicit user action (opening Appearance or switching to a non-default theme): retries once
    /// from `Failed` after a transient network error.
    Retry,
    Loaded {
        raw: Arc<str>,
        entries: Vec<Arc<Info>>,
    },
    Failed,
}

enum CatalogEffect {
    None,
    Fetch,
    Publish(Vec<Arc<Info>>),
}

fn step(state: &mut CatalogState, event: CatalogEvent) -> CatalogEffect {
    match (state, event) {
        (s @ CatalogState::Unloaded, CatalogEvent::Request | CatalogEvent::Retry)
        | (s @ CatalogState::Failed, CatalogEvent::Retry) => {
            *s = CatalogState::Loading;
            CatalogEffect::Fetch
        }
        (s @ CatalogState::Loading, CatalogEvent::Loaded { raw, entries }) => {
            *s = CatalogState::Ready(raw);
            CatalogEffect::Publish(entries)
        }
        (s @ CatalogState::Loading, CatalogEvent::Failed) => {
            *s = CatalogState::Failed;
            CatalogEffect::None
        }
        _ => CatalogEffect::None,
    }
}

enum WakeState {
    Unregistered,
    PendingBeforeRegister,
    Registered(rune::Waker),
}

enum WakeEvent {
    Register(rune::Waker),
    Notify,
}

fn step_wake(state: &mut WakeState, event: WakeEvent) -> Option<rune::Waker> {
    match (std::mem::replace(state, WakeState::Unregistered), event) {
        (WakeState::Unregistered | WakeState::Registered(_), WakeEvent::Register(w)) => {
            *state = WakeState::Registered(w);
            None
        }
        (WakeState::PendingBeforeRegister, WakeEvent::Register(w)) => {
            let fire = w.clone();
            *state = WakeState::Registered(w);
            Some(fire)
        }
        (WakeState::Unregistered | WakeState::PendingBeforeRegister, WakeEvent::Notify) => {
            *state = WakeState::PendingBeforeRegister;
            None
        }
        (WakeState::Registered(w), WakeEvent::Notify) => {
            let fire = w.clone();
            *state = WakeState::Registered(w);
            Some(fire)
        }
    }
}

static CATALOG: Mutex<CatalogState> = Mutex::new(CatalogState::Unloaded);
static WAKE: Mutex<WakeState> = Mutex::new(WakeState::Unregistered);

fn default_oc2_tokens() -> Tokens {
    Tokens::Asset {
        json: AssetJson::Static(DEFAULT_OC2_JSON),
        read: RwLock::new(None),
    }
}

pub(super) fn initial_desktop() -> Vec<Arc<Info>> {
    std::iter::once(Arc::new(Info {
        id: DEFAULT.into(),
        name: "衢江非遗 · 素宣朱印".into(), // [QJ-ICH]
        plugin_owned: false,
        tokens: default_oc2_tokens(),
    }))
    .chain(BUNDLED_HEADERS.iter().map(|&(id, name)| {
        Arc::new(Info {
            id: id.into(),
            name: name.into(),
            plugin_owned: false,
            tokens: Tokens::Pending,
        })
    }))
    .collect()
}

pub(super) fn raw_bytes() -> usize {
    CATALOG.try_lock().ok().map_or(0, |s| match &*s {
        CatalogState::Ready(raw) => raw.len(),
        CatalogState::Unloaded | CatalogState::Loading | CatalogState::Failed => 0,
    })
}

pub(super) fn register_waker(waker: rune::Waker) {
    let fire = {
        let mut state = WAKE.lock().unwrap_or_else(PoisonError::into_inner);
        step_wake(&mut state, WakeEvent::Register(waker))
    };
    if let Some(w) = fire {
        w();
    }
}

fn wake_ui() {
    let fire = {
        let mut state = WAKE.lock().unwrap_or_else(PoisonError::into_inner);
        step_wake(&mut state, WakeEvent::Notify)
    };
    if let Some(w) = fire {
        w();
    }
}

pub(super) fn ensure_loaded() {
    let effect = {
        let mut state = CATALOG.lock().unwrap_or_else(PoisonError::into_inner);
        step(&mut state, CatalogEvent::Request)
    };
    if matches!(effect, CatalogEffect::Fetch) {
        spawn_fetch();
    }
}

pub(super) fn retry_load() {
    let effect = {
        let mut state = CATALOG.lock().unwrap_or_else(PoisonError::into_inner);
        step(&mut state, CatalogEvent::Retry)
    };
    if matches!(effect, CatalogEffect::Fetch) {
        spawn_fetch();
    }
}

fn spawn_fetch() {
    let started = rune::task::spawn_background("web-themes", || {
        let fetched = opencode_kit::client::Server::anonymous("")
            .get_bytes_with_limit(THEMES_URL, MAX_THEMES_JSON_BYTES)
            .ok()
            .and_then(|bytes| String::from_utf8(bytes).ok())
            .and_then(|text| {
                let raw: Arc<str> = Arc::from(text);
                let entries = parse_fetched(Arc::clone(&raw))?;
                Some((raw, entries))
            });
        let event = match fetched {
            Some((raw, entries)) => CatalogEvent::Loaded { raw, entries },
            None => CatalogEvent::Failed,
        };
        let effect = {
            let mut state = CATALOG.lock().unwrap_or_else(PoisonError::into_inner);
            step(&mut state, event)
        };
        if let CatalogEffect::Publish(entries) = effect {
            apply_loaded_catalog(entries);
            GENERATION.fetch_add(1, Ordering::Release);
            crate::palette::prune_stale();
            wake_ui();
        }
    });
    if started.is_err() {
        let mut state = CATALOG.lock().unwrap_or_else(PoisonError::into_inner);
        drop(step(&mut state, CatalogEvent::Failed));
    }
}

fn skip_ws(s: &str, pos: usize) -> Option<usize> {
    let tail = s.get(pos..)?;
    Some(pos + (tail.len() - tail.trim_start().len()))
}

fn parse_fetched(raw: Arc<str>) -> Option<Vec<Arc<Info>>> {
    let s: &str = raw.as_ref();
    let after_open = s.trim_start().strip_prefix('[')?;
    let mut pos = s.len() - after_open.len();
    let mut list: Vec<(Head, Range<usize>)> = Vec::new();
    loop {
        pos = skip_ws(s, pos)?;
        let rest = s.get(pos..)?;
        if let Some(after_close) = rest.strip_prefix(']') {
            if !after_close.trim().is_empty() {
                return None;
            }
            break;
        }
        if rest.is_empty() {
            return None;
        }
        if !list.is_empty() {
            let after_comma = rest.strip_prefix(',')?;
            pos = skip_ws(s, s.len() - after_comma.len())?;
        }
        let rest = s.get(pos..)?;
        let mut one = serde_json::Deserializer::from_str(rest).into_iter::<Head>();
        let head = match one.next() {
            Some(Ok(head)) => head,
            Some(Err(_)) | None => return None,
        };
        let len = one.byte_offset();
        let end = pos.checked_add(len)?;
        if len == 0 || s.get(pos..end).is_none() {
            return None;
        }
        list.push((head, pos..end));
        pos = end;
    }
    if list.is_empty() {
        return None;
    }
    let asset = |range| Tokens::Asset {
        json: AssetJson::Fetched {
            raw: Arc::clone(&raw),
            range,
        },
        read: RwLock::new(None),
    };
    let default = list
        .iter()
        .find(|(h, _)| h.id == DEFAULT)
        .map_or_else(default_oc2_tokens, |(_, range)| asset(range.clone()));
    Some(
        std::iter::once(Arc::new(Info {
            id: DEFAULT.into(),
            name: "衢江非遗 · 素宣朱印".into(), // [QJ-ICH]
            plugin_owned: false,
            tokens: default,
        }))
        .chain(
            list.into_iter()
                .filter(|(h, _)| h.id != DEFAULT)
                .map(|(h, range)| {
                    Arc::new(Info {
                        id: h.id,
                        name: h.name,
                        plugin_owned: false,
                        tokens: asset(range),
                    })
                }),
        )
        .collect(),
    )
}

fn apply_loaded_catalog(loaded: Vec<Arc<Info>>) {
    let prev = {
        let mut guard = LIST.write().unwrap_or_else(PoisonError::into_inner);
        let existing = guard.as_deref();
        let mut merged: Vec<Arc<Info>> =
            Vec::with_capacity(loaded.len() + existing.map_or(0, <[Arc<Info>]>::len));
        for info in loaded {
            let pick = existing
                .and_then(|cur| {
                    cur.iter()
                        .find(|t| t.id == info.id && matches!(t.tokens, Tokens::Given(_)))
                })
                .map_or(info, Arc::clone);
            merged.push(pick);
        }
        if let Some(cur) = existing {
            for info in cur {
                if !merged.iter().any(|m| m.id == info.id) {
                    merged.push(Arc::clone(info));
                }
            }
        }
        guard.replace(Arc::from(merged.into_boxed_slice()))
    };
    drop(prev);
}
