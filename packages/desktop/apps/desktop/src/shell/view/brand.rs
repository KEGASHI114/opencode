// [QJ-ICH] Qujiang District ICH Museum brand emblem, carved seal, fretwork corners,
// celadon ice-crackle veil, and Song-style ink-wash landscape accents.

use rune::{Align, Color, El, Shadow, TextStyle, col, el, row, text};

use crate::palette::{Pal, Elevate as _};

/// Official platform display name across desktop chrome and landing views.
pub(crate) const PLATFORM_NAME: &str = "衢江区非遗馆智能平台";
/// Concise capability tagline shown beneath the draft landing title.
pub(crate) const PLATFORM_SUBTITLE: &str = "活动整理 · 宣传撰稿 · 名录检索 · 文档校对";

#[cfg(not(target_arch = "wasm32"))]
const EMBLEM_PNG: &[u8] = include_bytes!("../../../assets/brand/ich-emblem-256.png");
#[cfg(not(target_arch = "wasm32"))]
const SEAL_PNG: &[u8] = include_bytes!("../../../assets/brand/ich-seal-128.png");
#[cfg(not(target_arch = "wasm32"))]
const CORNER_TL_PNG: &[u8] = include_bytes!("../../../assets/brand/ich-corner-tl.png");
#[cfg(not(target_arch = "wasm32"))]
const CRACKLE_PNG: &[u8] = include_bytes!("../../../assets/brand/ich-celadon-crackle.png");
#[cfg(not(target_arch = "wasm32"))]
const LANDSCAPE_LIGHT_PNG: &[u8] = include_bytes!("../../../assets/brand/ich-ink-landscape-light.png");
#[cfg(not(target_arch = "wasm32"))]
const LANDSCAPE_DARK_PNG: &[u8] = include_bytes!("../../../assets/brand/ich-ink-landscape-dark.png");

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

#[cfg(not(target_arch = "wasm32"))]
fn decode_rgba(bytes: &[u8]) -> Option<(u32, u32, Vec<u8>)> {
    let img = rune::image::png_rgba8(bytes).ok()?;
    let (w, h) = img.dimensions();
    let expected = (w as usize).checked_mul(h as usize)?.checked_mul(4)?;
    let raw = img.into_raw();
    (w > 0 && h > 0 && raw.len() == expected).then_some((w, h, raw))
}

#[cfg(not(target_arch = "wasm32"))]
fn flip_rgba(w: u32, h: u32, src: &[u8], flip_x: bool, flip_y: bool) -> rune::Pixels {
    if !flip_x && !flip_y {
        return rune::Pixels::from_rgba(w, h, src.to_vec());
    }
    let (wu, hu) = (w as usize, h as usize);
    let mut dst = vec![0u8; src.len()];
    for y in 0..hu {
        let dy = if flip_y { hu - 1 - y } else { y };
        for x in 0..wu {
            let dx = if flip_x { wu - 1 - x } else { x };
            let si = (y * wu + x) * 4;
            let di = (dy * wu + dx) * 4;
            dst[di..di + 4].copy_from_slice(&src[si..si + 4]);
        }
    }
    rune::Pixels::from_rgba(w, h, dst)
}

/// Renders the embedded circular China ICH emblem at `size × size` points, decoded once per thread.
#[cfg(not(target_arch = "wasm32"))]
pub(crate) fn brand_emblem(size: f32) -> El {
    thread_local! {
        static EMBLEM: std::cell::OnceCell<Option<rune::Pixels>> = const { std::cell::OnceCell::new() };
    }
    EMBLEM.with(|cell| {
        let maybe = cell.get_or_init(|| {
            let (w, h, raw) = decode_rgba(EMBLEM_PNG)?;
            Some(rune::Pixels::from_rgba(w, h, raw))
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

/// Renders the traditional square cinnabar chop seal (「衢江非遗」) placed beside the title plaque.
pub(crate) fn brand_seal(p: &Pal, size: f32) -> El {
    let seal = seal_image(size);
    if p.dark { seal.radius(4.0).border(1.0, bronze(p).alpha(0.55)) } else { seal }
}

#[cfg(not(target_arch = "wasm32"))]
fn seal_image(size: f32) -> El {
    thread_local! {
        static SEAL: std::cell::OnceCell<Option<rune::Pixels>> = const { std::cell::OnceCell::new() };
    }
    SEAL.with(|cell| {
        let maybe = cell.get_or_init(|| {
            let (w, h, raw) = decode_rgba(SEAL_PNG)?;
            Some(rune::Pixels::from_rgba(w, h, raw))
        });
        match maybe {
            Some(px) => el()
                .key("ich-brand-seal")
                .a11y_hidden()
                .size(size, size)
                .pixels_fit(px, rune::SurfaceFit::Fit),
            None => el().size(size, size),
        }
    })
}

#[cfg(target_arch = "wasm32")]
fn seal_image(size: f32) -> El {
    el().key("ich-brand-seal")
        .a11y_hidden()
        .size(size, size)
        .radius(4.0)
        .center()
        .fill(hex("#9c1717", Color::BLACK))
        .child(text("印").font(TextStyle::new(size * 0.52, 600.0).lh(size)).color(Color::WHITE))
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
    let frame = el()
        .key("ich-brand-medallion")
        .padding(4.0)
        .radius(outer_r)
        .center()
        .fill(p.layer1)
        .border(1.0, bronze(p).alpha(if p.dark { 0.44 } else { 0.42 }))
        .border_layout()
        .elevate(p.raised);
    // [QJ-ICH] Keep both rings on CPU, without the extra blurred halo.
    static CPU_ONLY: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    if *CPU_ONLY.get_or_init(|| {
        crate::appearance::renderer::effective_launch_renderer() == crate::settings::Renderer::Cpu
    }) {
        return frame.child(inner);
    }
    frame
        .box_shadow(Shadow {
            blur: 14.0,
            color: cinnabar(p).alpha(if p.dark { 0.24 } else { 0.13 }),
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
        .child(el().w_full().h(2.5).fill(cinnabar(p).alpha(if p.dark { 0.84 } else { 0.92 })))
        .child(el().w_full().h(1.0).fill(bronze(p).alpha(if p.dark { 0.30 } else { 0.38 })))
}

/// Museum-grade Xuan paper atmospheric backdrop: celadon ice-crackle upper shoulders and
/// Song-style ink-wash Qujiang mountains & bronze river ripples along the lower margin.
#[cfg(not(target_arch = "wasm32"))]
pub(crate) fn museum_backdrop(p: &Pal, show: bool) -> Vec<El> {
    if !show {
        return Vec::new();
    }
    thread_local! {
        static CRACKLE: std::cell::OnceCell<Option<[rune::Pixels; 2]>> = const { std::cell::OnceCell::new() };
        static LAND_LIGHT: std::cell::OnceCell<Option<rune::Pixels>> = const { std::cell::OnceCell::new() };
        static LAND_DARK: std::cell::OnceCell<Option<rune::Pixels>> = const { std::cell::OnceCell::new() };
    }
    let mut layers = Vec::with_capacity(3);
    CRACKLE.with(|cell| {
        let pair = cell.get_or_init(|| {
            let (w, h, raw) = decode_rgba(CRACKLE_PNG)?;
            Some([
                flip_rgba(w, h, &raw, false, false),
                flip_rgba(w, h, &raw, true, false),
            ])
        });
        if let Some([left_px, right_px]) = pair {
            layers.push(
                el().key("ich-crackle-tl")
                    .pin(Some(0.0), Some(4.0), None, None)
                    .size(380.0, 228.0)
                    .a11y_hidden()
                    .inert()
                    .pixels_fit(left_px, rune::SurfaceFit::Fit),
            );
            layers.push(
                el().key("ich-crackle-tr")
                    .pin(None, Some(4.0), Some(0.0), None)
                    .size(380.0, 228.0)
                    .a11y_hidden()
                    .inert()
                    .pixels_fit(right_px, rune::SurfaceFit::Fit),
            );
        }
    });
    let land = if p.dark {
        LAND_DARK.with(|cell| {
            cell.get_or_init(|| {
                let (w, h, raw) = decode_rgba(LANDSCAPE_DARK_PNG)?;
                Some(rune::Pixels::from_rgba(w, h, raw))
            })
            .as_ref()
            .map(|px| {
                el().key("ich-landscape-dark")
                    .pin(Some(0.0), None, Some(0.0), Some(0.0))
                    .w_full()
                    .h(156.0)
                    .a11y_hidden()
                    .inert()
                    .pixels_fit(px, rune::SurfaceFit::Stretch)
            })
        })
    } else {
        LAND_LIGHT.with(|cell| {
            cell.get_or_init(|| {
                let (w, h, raw) = decode_rgba(LANDSCAPE_LIGHT_PNG)?;
                Some(rune::Pixels::from_rgba(w, h, raw))
            })
            .as_ref()
            .map(|px| {
                el().key("ich-landscape-light")
                    .pin(Some(0.0), None, Some(0.0), Some(0.0))
                    .w_full()
                    .h(156.0)
                    .a11y_hidden()
                    .inert()
                    .pixels_fit(px, rune::SurfaceFit::Stretch)
            })
        })
    };
    if let Some(node) = land {
        layers.push(node);
    }
    layers
}

#[cfg(target_arch = "wasm32")]
pub(crate) fn museum_backdrop(_p: &Pal, _show: bool) -> Vec<El> {
    Vec::new()
}

/// Traditional Chinese 回纹 (key-fret) four-corner archival mounting ornaments.
#[cfg(not(target_arch = "wasm32"))]
pub(crate) fn corner_ornaments(_p: &Pal, show: bool) -> Vec<El> {
    if !show {
        return Vec::new();
    }
    thread_local! {
        static CORNERS: std::cell::OnceCell<Option<[rune::Pixels; 4]>> = const { std::cell::OnceCell::new() };
    }
    CORNERS.with(|cell| {
        let maybe = cell.get_or_init(|| {
            let (w, h, raw) = decode_rgba(CORNER_TL_PNG)?;
            Some([
                flip_rgba(w, h, &raw, false, false),
                flip_rgba(w, h, &raw, true, false),
                flip_rgba(w, h, &raw, false, true),
                flip_rgba(w, h, &raw, true, true),
            ])
        });
        let Some([tl, tr, bl, br]) = maybe else {
            return Vec::new();
        };
        let sz = 58.0_f32;
        let ix = 16.0_f32;
        let it = 16.0_f32;
        let ib = 16.0_f32;
        vec![
            el().key("ich-corner-tl").size(sz, sz).pin(Some(ix), Some(it), None, None).a11y_hidden().inert().pixels_fit(tl, rune::SurfaceFit::Fit),
            el().key("ich-corner-tr").size(sz, sz).pin(None, Some(it), Some(ix), None).a11y_hidden().inert().pixels_fit(tr, rune::SurfaceFit::Fit),
            el().key("ich-corner-bl").size(sz, sz).pin(Some(ix), None, None, Some(ib)).a11y_hidden().inert().pixels_fit(bl, rune::SurfaceFit::Fit),
            el().key("ich-corner-br").size(sz, sz).pin(None, None, Some(ix), Some(ib)).a11y_hidden().inert().pixels_fit(br, rune::SurfaceFit::Fit),
        ]
    })
}

#[cfg(target_arch = "wasm32")]
pub(crate) fn corner_ornaments(p: &Pal, show: bool) -> Vec<El> {
    if !show {
        return Vec::new();
    }
    let line = bronze(p).alpha(if p.dark { 0.24 } else { 0.34 });
    let make = |key: &'static str, left: bool, top: bool| {
        let arm = 18.0_f32;
        let hx = left.then_some(0.0);
        let hr = (!left).then_some(0.0);
        let vy = top.then_some(0.0);
        let vb = (!top).then_some(0.0);
        el().key(key)
            .size(arm, arm)
            .pin(left.then_some(18.0), top.then_some(20.0), (!left).then_some(18.0), (!top).then_some(18.0))
            .a11y_hidden()
            .inert()
            .child(el().pin(hx, vy, hr, vb).size(arm, 1.0).fill(line))
            .child(el().pin(hx, vy, hr, vb).size(1.0, arm).fill(line))
    };
    vec![
        make("ich-corner-tl", true, true),
        make("ich-corner-tr", false, true),
        make("ich-corner-bl", true, false),
        make("ich-corner-br", false, false),
    ]
}

/// Centered landing plaque shown above the new-session composer.
pub(crate) fn draft_hero(p: &Pal, compact: bool) -> El {
    let rule_w = if compact { 18.0 } else { 36.0 };
    let line_c = bronze(p).alpha(if p.dark { 0.48 } else { 0.56 });
    let dot_c = cinnabar(p).alpha(if p.dark { 0.78 } else { 0.76 });
    let title_style = TextStyle::new(if compact { 22.0 } else { 28.0 }, 600.0)
        .lh(if compact { 30.0 } else { 36.0 })
        .tracking(if compact { 2.0 } else { 4.2 });
    let sub_style = TextStyle::new(if compact { 12.5 } else { 13.5 }, 440.0)
        .lh(18.0)
        .tracking(if compact { 0.5 } else { 1.1 });
    let title_row = row()
        .key("draft-hero-title-row")
        .mt(if compact { 12.0 } else { 15.0 })
        .gap(if compact { 8.0 } else { 10.0 })
        .center_y()
        .justify_center()
        .child(
            text(PLATFORM_NAME)
                .key("draft-hero-title")
                .font(title_style)
                .color(p.text)
                .align(Align::Center),
        )
        .child(brand_seal(p, if compact { 24.0 } else { 30.0 }));
    let sub = row()
        .key("draft-hero-subtitle")
        .mt(9.0)
        .gap(if compact { 6.0 } else { 10.0 })
        .center_y()
        .justify_center()
        .child(el().size(rule_w, 1.0).fill(line_c).a11y_hidden())
        .child(el().size(3.5, 3.5).radius(1.75).fill(dot_c).a11y_hidden())
        .child(text(PLATFORM_SUBTITLE).font(sub_style).color(p.muted).align(Align::Center))
        .child(el().size(3.5, 3.5).radius(1.75).fill(dot_c).a11y_hidden())
        .child(el().size(rule_w, 1.0).fill(line_c).a11y_hidden());
    col()
        .key("draft-hero")
        .w_full()
        .items_center()
        .child(brand_medallion(p, if compact { 52.0 } else { 70.0 }))
        .child(title_row)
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
            row()
                .center_y()
                .justify_center()
                .gap(8.0)
                .child(
                    text(PLATFORM_NAME)
                        .font(TextStyle::new(20.0, 600.0).lh(26.0).tracking(2.2))
                        .color(p.text)
                        .align(Align::Center),
                )
                .child(brand_seal(p, 22.0)),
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
            row()
                .mt(18.0)
                .center_y()
                .justify_center()
                .gap(10.0)
                .child(
                    text(PLATFORM_NAME)
                        .font(TextStyle::new(26.0, 600.0).lh(34.0).tracking(3.5))
                        .color(p.text)
                        .align(Align::Center),
                )
                .child(brand_seal(p, 28.0)),
        )
        .child(track)
        .child(
            text("正在准备馆内工作空间…")
                .mt(12.0)
                .font(TextStyle::new(12.5, 440.0).lh(18.0).tracking(0.6))
                .color(p.faint),
        )
}
