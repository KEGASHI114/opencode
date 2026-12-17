// [QJ-ICH] Qujiang District ICH Museum brand emblem, plaque headers, and classical rule accents.

use rune::{Align, Color, El, Shadow, TextStyle, col, el, row, text};

use crate::palette::{Pal, Elevate as _};

/// Official platform display name across desktop chrome and landing views.
pub(crate) const PLATFORM_NAME: &str = "衢江区非遗馆智能平台";
/// Concise capability tagline shown beneath the draft landing title.
pub(crate) const PLATFORM_SUBTITLE: &str = "活动整理 · 宣传撰稿 · 名录检索 · 文档校对";

#[cfg(not(target_arch = "wasm32"))]
const EMBLEM_PNG: &[u8] = include_bytes!("../../../assets/brand/ich-emblem-256.png");

fn hex(code: &str, fallback: Color) -> Color {
    rune::color::hex(code).unwrap_or(fallback)
}

fn cinnabar(p: &Pal) -> Color {
    if p.dark {
        hex("#b83232", p.accent)
    } else {
        hex("#8d1414", p.accent)
    }
}

fn bronze(p: &Pal) -> Color {
    if p.dark {
        hex("#d8b982", p.warning)
    } else {
        hex("#9a7b3e", p.warning)
    }
}

/// Renders the embedded circular China ICH emblem at `size × size` points, decoded once per thread.
#[cfg(not(target_arch = "wasm32"))]
pub(crate) fn brand_emblem(size: f32) -> El {
    thread_local! {
        static EMBLEM: std::cell::OnceCell<Option<rune::Pixels>> = const { std::cell::OnceCell::new() };
    }
    EMBLEM.with(|cell| {
        let maybe = cell.get_or_init(|| {
            let img = rune::image::png_rgba8(EMBLEM_PNG).ok()?;
            let (w, h) = img.dimensions();
            let expected = (w as usize).checked_mul(h as usize)?.checked_mul(4)?;
            let raw = img.into_raw();
            (w > 0 && h > 0 && raw.len() == expected).then(|| rune::Pixels::from_rgba(w, h, raw))
        });
        match maybe {
            Some(px) => el()
                .role("img")
                .label(PLATFORM_NAME)
                .size(size, size)
                .radius(size / 2.0)
                .clip_rounded(size / 2.0)
                .pixels_fit(px, rune::SurfaceFit::Fit),
            None => el().size(size, size),
        }
    })
}

#[cfg(target_arch = "wasm32")]
pub(crate) fn brand_emblem(size: f32) -> El {
    // [QJ-ICH] The browser bundle does not embed the native PNG decoder.
    el().role("img").label(PLATFORM_NAME).size(size, size).center()
        .radius(size / 2.0).fill(hex("#8d1414", Color::BLACK))
        .child(text("遗").font(TextStyle::new(size * 0.6, 650.0).lh(size)).color(Color::WHITE))
}

/// Frames the emblem inside a refined double-ring seal medallion (outer antique bronze, inner cinnabar).
pub(crate) fn brand_medallion(p: &Pal, size: f32) -> El {
    let inner_r = (size + 4.0) / 2.0;
    let outer_r = (size + 12.0) / 2.0;
    let inner = el()
        .padding(2.0)
        .radius(inner_r)
        .center()
        .border(1.0, cinnabar(p).alpha(if p.dark { 0.28 } else { 0.18 }))
        .border_layout()
        .child(brand_emblem(size));
    el()
        .key("ich-brand-medallion")
        .padding(4.0)
        .radius(outer_r)
        .center()
        .fill(p.layer1)
        .border(1.0, bronze(p).alpha(if p.dark { 0.44 } else { 0.40 }))
        .border_layout()
        .elevate(p.raised)
        .box_shadow(Shadow {
            blur: 14.0,
            color: cinnabar(p).alpha(if p.dark { 0.24 } else { 0.12 }),
            ..Shadow::default()
        })
        .child(inner)
}

/// Classical double-line top border rule (朱丝栏): cinnabar band over a hairline bronze rule.
pub(crate) fn top_cinnabar_rule(p: &Pal) -> El {
    col()
        .key("ich-top-rule")
        .pin(Some(0.0), Some(0.0), Some(0.0), None)
        .gap(2.0)
        .a11y_hidden()
        .inert()
        .child(el().w_full().h(2.0).fill(cinnabar(p).alpha(if p.dark { 0.82 } else { 0.90 })))
        .child(el().w_full().h(1.0).fill(bronze(p).alpha(if p.dark { 0.28 } else { 0.34 })))
}

fn corner_bracket(key: &'static str, p: &Pal, left: bool, top: bool) -> El {
    let line = bronze(p).alpha(if p.dark { 0.24 } else { 0.34 });
    let seal = cinnabar(p).alpha(if p.dark { 0.28 } else { 0.28 });
    let arm = 16.0_f32;
    let hx = if left { Some(0.0) } else { None };
    let hr = if left { None } else { Some(0.0) };
    let vy = if top { Some(0.0) } else { None };
    let vb = if top { None } else { Some(0.0) };
    let inset_x = 18.0_f32;
    let inset_t = 20.0_f32;
    let inset_b = 18.0_f32;
    let mut box_el = el()
        .key(key)
        .size(arm, arm)
        .pin(
            left.then_some(inset_x),
            top.then_some(inset_t),
            (!left).then_some(inset_x),
            (!top).then_some(inset_b),
        )
        .a11y_hidden()
        .inert()
        .child(el().pin(hx, vy, hr, vb).size(arm, 1.0).fill(line))
        .child(el().pin(hx, vy, hr, vb).size(1.0, arm).fill(line));
    box_el = box_el.child(
        el().pin(
            left.then_some(4.0),
            top.then_some(4.0),
            (!left).then_some(4.0),
            (!top).then_some(4.0),
        )
        .size(2.5, 2.5)
        .fill(seal),
    );
    box_el
}

/// Subtle four-corner archival mounting brackets around wide draft canvases.
pub(crate) fn corner_ornaments(p: &Pal, show: bool) -> Vec<El> {
    if !show {
        return Vec::new();
    }
    vec![
        corner_bracket("ich-corner-tl", p, true, true),
        corner_bracket("ich-corner-tr", p, false, true),
        corner_bracket("ich-corner-bl", p, true, false),
        corner_bracket("ich-corner-br", p, false, false),
    ]
}

/// Centered landing plaque shown above the new-session composer.
pub(crate) fn draft_hero(p: &Pal, compact: bool) -> El {
    let rule_w = if compact { 16.0 } else { 30.0 };
    let line_c = bronze(p).alpha(if p.dark { 0.44 } else { 0.50 });
    let dot_c = cinnabar(p).alpha(if p.dark { 0.72 } else { 0.68 });
    let title_style = TextStyle::new(if compact { 22.0 } else { 28.0 }, 600.0)
        .lh(if compact { 30.0 } else { 36.0 })
        .tracking(if compact { 2.0 } else { 4.0 });
    let sub_style = TextStyle::new(if compact { 12.5 } else { 13.5 }, 440.0)
        .lh(18.0)
        .tracking(if compact { 0.4 } else { 0.9 });
    let sub = row()
        .key("draft-hero-subtitle")
        .mt(8.0)
        .gap(if compact { 6.0 } else { 10.0 })
        .center_y()
        .justify_center()
        .child(el().size(rule_w, 1.0).fill(line_c).a11y_hidden())
        .child(el().size(3.0, 3.0).radius(1.5).fill(dot_c).a11y_hidden())
        .child(text(PLATFORM_SUBTITLE).font(sub_style).color(p.muted).align(Align::Center))
        .child(el().size(3.0, 3.0).radius(1.5).fill(dot_c).a11y_hidden())
        .child(el().size(rule_w, 1.0).fill(line_c).a11y_hidden());
    col()
        .key("draft-hero")
        .w_full()
        .items_center()
        .child(brand_medallion(p, if compact { 52.0 } else { 68.0 }))
        .child(
            text(PLATFORM_NAME)
                .key("draft-hero-title")
                .mt(if compact { 12.0 } else { 14.0 })
                .font(title_style)
                .color(p.text)
                .align(Align::Center),
        )
        .child(sub)
}

/// Compact emblem + platform title chip placed in the horizontal titlebar.
pub(crate) fn titlebar_brand(p: &Pal, show_title: bool) -> El {
    let mut chip = row()
        .key("titlebar-brand")
        .center_y()
        .gap(7.0)
        .pl(2.0)
        .pr(2.0)
        .window_drag()
        .child(brand_emblem(18.0));
    if show_title {
        chip = chip.child(
            text(PLATFORM_NAME)
                .font(TextStyle::new(13.0, 600.0).lh(16.0).tracking(0.6))
                .color(p.text),
        );
    }
    chip.child(
        el().key("titlebar-brand-sep")
            .ml(6.0)
            .size(1.0, 14.0)
            .fill(bronze(p).alpha(if p.dark { 0.30 } else { 0.38 }))
            .a11y_hidden(),
    )
}

/// Centered emblem + title used on the server connect / pairing view.
pub(crate) fn connect_hero(p: &Pal) -> El {
    col()
        .key("server-connect-brand")
        .items_center()
        .gap(12.0)
        .child(brand_medallion(p, 56.0))
        .child(
            text(PLATFORM_NAME)
                .font(TextStyle::new(20.0, 600.0).lh(26.0).tracking(2.2))
                .color(p.text)
                .align(Align::Center),
        )
}

/// Centered startup splash emblem with an expanding cinnabar progress rule.
pub(crate) fn splash_hero(p: &Pal, progress: f32) -> El {
    let track_w = 148.0_f32;
    let fill_w = (track_w * progress.clamp(0.0, 1.0)).max(2.0);
    let track = el()
        .mt(18.0)
        .size(track_w, 2.0)
        .radius(1.0)
        .fill(bronze(p).alpha(if p.dark { 0.24 } else { 0.26 }))
        .child(el().size(fill_w, 2.0).radius(1.0).fill(cinnabar(p)));
    col()
        .key("first-launch-splash-brand")
        .items_center()
        .child(brand_medallion(p, 82.0))
        .child(
            text(PLATFORM_NAME)
                .mt(18.0)
                .font(TextStyle::new(26.0, 600.0).lh(34.0).tracking(3.5))
                .color(p.text)
                .align(Align::Center),
        )
        .child(track)
        .child(
            text("正在准备馆内工作空间…")
                .mt(12.0)
                .font(TextStyle::new(12.5, 440.0).lh(18.0).tracking(0.6))
                .color(p.faint),
        )
}
