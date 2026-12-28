//! OpenFX effects that check whether a host follows the OpenFX rules.
//!
//! They are used as a chain of three on one picture: `Pattern` draws a picture whose every pixel says
//! where and when it is, a rule effect does one thing with it, and `Judge` looks at what the host
//! passed on, compares it with the answer worked out from the rule, and writes pass or fail to a
//! report. The check is made inside the host, on its own pixels, so no export is involved.
//!
//! `Judge` appends one line of JSON per render to the file named in `OFX_HOST_TESTS_REPORT`
//! (`ofx-host-tests.jsonl` in the temporary folder without it). It also turns the picture green or red.
//!
//! Positions are canonical, y up, as OpenFX has them. Times are in frames.

mod ffi;

use std::ffi::{CStr, c_char, c_int, c_void};
use std::io::Write;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::ptr::{null, null_mut};
use std::sync::OnceLock;
use std::sync::atomic::{AtomicPtr, AtomicU64, Ordering};

use ffi::*;

const PATTERN: usize = 0;
const JUDGE: usize = 1;
const PLAIN: usize = 2;
const ALPHA: usize = 3;
const HOLD: usize = 4;
const PREVIOUS: usize = 5;
const REACH: usize = 6;
const POSITION: usize = 7;
/// Judges with the rule already chosen, in the order of `RULES`: some hosts' scripts can't set a parameter.
const JUDGES: usize = 8;
/// For `compare.py`: draws a picture from a file, and saves the picture it gets to one.
const PICTURE: usize = 14;
const SAVE: usize = 15;
/// These pass the picture on when the host did what they check, and draw black when not, so `plain` judges them.
const SIZE: usize = 16;
const LASTS: usize = 17;
const HEIGHT: usize = 18;

const LABELS: [&CStr; 19] = [
    c"Host Test Pattern",
    c"Host Test Judge",
    c"Host Test Plain",
    c"Host Test Alpha",
    c"Host Test Hold",
    c"Host Test Previous",
    c"Host Test Reach",
    c"Host Test Position",
    c"Host Test Judge plain",
    c"Host Test Judge alpha",
    c"Host Test Judge hold",
    c"Host Test Judge previous",
    c"Host Test Judge reach",
    c"Host Test Judge position",
    c"Host Test Picture",
    c"Host Test Save",
    c"Host Test Size",
    c"Host Test Lasts",
    c"Host Test Height",
];
/// The rules in the order of Judge's menu: rule effect `PLAIN + i`.
const RULES: [&CStr; 6] = [
    c"plain",
    c"alpha",
    c"hold",
    c"previous",
    c"reach",
    c"position",
];

/// What `Alpha` writes, not premultiplied.
const STRAIGHT: [f32; 4] = [0.8, 0.4, 0.2, 0.5];
/// Where `Position`'s point is by default, as a fraction of the picture.
const POINT: [f64; 2] = [0.25, 0.75];
/// Half the side of the square it draws there, as a fraction of the picture's height.
const HALF: f64 = 0.1;
/// The first and last frame of `Picture`, as in `compare.py`.
const LENGTH: [f64; 2] = [0.0, 479.0];
const TOLERANCE: f32 = 0.01;

/// What `Lasts` was told of the time, when asked for its region of definition: bits of the effect's
/// duration and frame rate.
static TOLD: [AtomicU64; 2] = [AtomicU64::new(0), AtomicU64::new(0)];

static HOST: AtomicPtr<OfxHost> = AtomicPtr::new(null_mut());
static SUITES: OnceLock<Suites> = OnceLock::new();

fn suites() -> &'static Suites {
    SUITES.get().expect("OfxActionLoad has not run")
}

unsafe extern "C" fn set_host(host: *mut OfxHost) {
    HOST.store(host, Ordering::SeqCst);
}

struct Plug(OfxPlugin);
// SAFETY: the table is immutable and only holds pointers to 'static data.
unsafe impl Sync for Plug {}

macro_rules! plug {
    ($id:expr, $k:expr) => {
        Plug(OfxPlugin {
            plugin_api: c"OfxImageEffectPluginAPI".as_ptr(),
            api_version: 1,
            plugin_identifier: $id.as_ptr(),
            version_major: 1,
            version_minor: 0,
            set_host,
            main_entry: entry::<{ $k }>,
        })
    };
}

static PLUGINS: [Plug; 19] = [
    plug!(c"org.ofxhosttests.pattern", PATTERN),
    plug!(c"org.ofxhosttests.judge", JUDGE),
    plug!(c"org.ofxhosttests.plain", PLAIN),
    plug!(c"org.ofxhosttests.alpha", ALPHA),
    plug!(c"org.ofxhosttests.hold", HOLD),
    plug!(c"org.ofxhosttests.previous", PREVIOUS),
    plug!(c"org.ofxhosttests.reach", REACH),
    plug!(c"org.ofxhosttests.position", POSITION),
    plug!(c"org.ofxhosttests.judge_plain", JUDGES),
    plug!(c"org.ofxhosttests.judge_alpha", JUDGES + 1),
    plug!(c"org.ofxhosttests.judge_hold", JUDGES + 2),
    plug!(c"org.ofxhosttests.judge_previous", JUDGES + 3),
    plug!(c"org.ofxhosttests.judge_reach", JUDGES + 4),
    plug!(c"org.ofxhosttests.judge_position", JUDGES + 5),
    plug!(c"org.ofxhosttests.picture", PICTURE),
    plug!(c"org.ofxhosttests.save", SAVE),
    plug!(c"org.ofxhosttests.size", SIZE),
    plug!(c"org.ofxhosttests.lasts", LASTS),
    plug!(c"org.ofxhosttests.height", HEIGHT),
];

#[unsafe(no_mangle)]
pub extern "C" fn OfxGetNumberOfPlugins() -> c_int {
    PLUGINS.len() as c_int
}

#[unsafe(no_mangle)]
pub extern "C" fn OfxGetPlugin(nth: c_int) -> *mut OfxPlugin {
    usize::try_from(nth)
        .ok()
        .and_then(|n| PLUGINS.get(n))
        .map_or(null_mut(), |p| &p.0 as *const OfxPlugin as *mut OfxPlugin)
}

unsafe extern "C" fn entry<const K: usize>(
    action: *const c_char,
    handle: *const c_void,
    in_args: Props,
    out_args: Props,
) -> Status {
    let action = unsafe { CStr::from_ptr(action) }.to_bytes();
    let status = catch_unwind(AssertUnwindSafe(|| unsafe {
        dispatch(K, action, handle as Effect, in_args, out_args)
    }))
    .unwrap_or(FAILED);
    trace(K, action, status);
    status
}

unsafe fn dispatch(
    k: usize,
    action: &[u8],
    effect: Effect,
    in_args: Props,
    out_args: Props,
) -> Status {
    unsafe {
        match action {
            b"OfxActionLoad" => {
                if SUITES.get().is_none() {
                    let Some(s) = Suites::fetch(HOST.load(Ordering::SeqCst)) else {
                        return ERR_UNSUPPORTED;
                    };
                    let _ = SUITES.set(s);
                }
                OK
            }
            b"OfxActionDescribe" => describe(k, effect),
            b"OfxImageEffectActionDescribeInContext" => describe_in_context(k, effect),
            b"OfxImageEffectActionGetClipPreferences" if k == ALPHA => {
                suites().set_str(
                    out_args,
                    c"OfxImageEffectPropPreMultiplication",
                    0,
                    c"OfxImageAlphaUnPremultiplied",
                );
                OK
            }
            // The picture changes with time although nothing else does.
            b"OfxImageEffectActionGetClipPreferences" if k == PATTERN || k == PICTURE => {
                suites().set_int(out_args, c"OfxImageEffectFrameVarying", 0, 1);
                OK
            }
            b"OfxImageEffectActionIsIdentity" if k == HOLD => {
                suites().set_str(out_args, c"OfxPropName", 0, c"Source");
                let time = suites().get_dbl(in_args, c"OfxPropTime", 0).unwrap_or(0.0);
                suites().set_dbl(out_args, c"OfxPropTime", 0, held(time));
                OK
            }
            b"OfxImageEffectActionGetFramesNeeded" if k == PREVIOUS || k == HOLD => {
                let time = suites().get_dbl(in_args, c"OfxPropTime", 0).unwrap_or(0.0);
                let t = if k == HOLD { held(time) } else { time - 1.0 };
                suites().set_dbl(out_args, c"OfxImageClipPropFrameRange_Source", 0, t);
                suites().set_dbl(out_args, c"OfxImageClipPropFrameRange_Source", 1, t);
                OK
            }
            b"OfxImageEffectActionGetRegionOfDefinition" if k == REACH => {
                reach_rod(effect, in_args, out_args)
            }
            b"OfxImageEffectActionGetRegionOfDefinition" if k == LASTS => {
                // Only the first answer counts: a later one may come from a render.
                for (told, now) in TOLD.iter().zip(lasts(effect)) {
                    let _ =
                        told.compare_exchange(0, now.to_bits(), Ordering::SeqCst, Ordering::SeqCst);
                }
                REPLY_DEFAULT
            }
            // The whole picture and nothing around it, whatever arrives.
            b"OfxImageEffectActionGetRegionOfDefinition" if k == PICTURE || k == SAVE => {
                let [x, y, w, h] = project(effect);
                for (i, v) in [x, y, x + w, y + h].into_iter().enumerate() {
                    suites().set_dbl(
                        out_args,
                        c"OfxImageEffectPropRegionOfDefinition",
                        i as c_int,
                        v,
                    );
                }
                OK
            }
            b"OfxImageEffectActionGetTimeDomain" if k == PICTURE => {
                for (i, v) in LENGTH.into_iter().enumerate() {
                    suites().set_dbl(out_args, c"OfxImageEffectPropFrameRange", i as c_int, v);
                }
                OK
            }
            b"OfxImageEffectActionRender" => render(k, effect, in_args),
            // "Reply default" is allowed here too, but Resolve then refuses the effect.
            b"OfxActionCreateInstance" | b"OfxActionDestroyInstance" | b"OfxActionUnload" => OK,
            _ => REPLY_DEFAULT,
        }
    }
}

/// Notes what the host asked for and what it got, in the file named in `OFX_HOST_TESTS_TRACE`.
fn trace(k: usize, action: &[u8], status: Status) {
    if let Some(path) = std::env::var_os("OFX_HOST_TESTS_TRACE")
        && let Ok(mut f) = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(path)
    {
        let _ = f.write_all(
            format!(
                "{} {} {status}\n",
                LABELS[k].to_string_lossy(),
                String::from_utf8_lossy(action)
            )
            .as_bytes(),
        );
    }
}

unsafe fn describe(k: usize, effect: Effect) -> Status {
    let s = suites();
    unsafe {
        let mut p = null_mut();
        (s.fx.get_property_set)(effect, &mut p);
        s.set_str(p, c"OfxPropLabel", 0, LABELS[k]);
        s.set_str(p, c"OfxImageEffectPluginPropGrouping", 0, c"OFX Host Tests");
        s.set_str(
            p,
            c"OfxImageEffectPropSupportedContexts",
            0,
            c"OfxImageEffectContextFilter",
        );
        s.set_str(
            p,
            c"OfxImageEffectPropSupportedContexts",
            1,
            c"OfxImageEffectContextGeneral",
        );
        s.set_str(
            p,
            c"OfxImageEffectPropSupportedPixelDepths",
            0,
            c"OfxBitDepthFloat",
        );
        s.set_str(
            p,
            c"OfxImageEffectPluginRenderThreadSafety",
            0,
            c"OfxImageEffectRenderInstanceSafe",
        );
        s.set_int(p, c"OfxImageEffectPluginPropHostFrameThreading", 0, 0);
        s.set_int(p, c"OfxImageEffectPropSupportsMultiResolution", 0, 1);
        s.set_int(p, c"OfxImageEffectPropSupportsTiles", 0, 0);
        s.set_int(p, c"OfxImageEffectPropTemporalClipAccess", 0, temporal(k));
    }
    OK
}

/// The frame `Hold` shows at `time`: the third of each group of 16. It stays near `time`, as some hosts
/// count from the start of the timeline and so give a clip's first frame a large number.
fn held(time: f64) -> f64 {
    (time / 16.0).floor() * 16.0 + 2.0
}

/// The kind of the parameter of `Size` and `Height`, and its default as a fraction of the picture.
fn size(k: usize) -> (&'static CStr, f64) {
    if k == SIZE {
        (c"OfxParamDoubleTypeX", 0.25)
    } else {
        (c"OfxParamDoubleTypeY", 0.5)
    }
}

fn is_judge(k: usize) -> bool {
    k == JUDGE || (JUDGES..PICTURE).contains(&k)
}

fn temporal(k: usize) -> c_int {
    matches!(k, HOLD | PREVIOUS) as c_int
}

unsafe fn describe_in_context(k: usize, effect: Effect) -> Status {
    let s = suites();
    unsafe {
        for (name, temporal) in [(c"Output", 0), (c"Source", temporal(k))] {
            let mut p = null_mut();
            (s.fx.clip_define)(effect, name.as_ptr(), &mut p);
            s.set_str(
                p,
                c"OfxImageEffectPropSupportedComponents",
                0,
                c"OfxImageComponentRGBA",
            );
            s.set_int(p, c"OfxImageEffectPropTemporalClipAccess", 0, temporal);
            s.set_int(p, c"OfxImageEffectPropSupportsTiles", 0, 0);
        }
        let mut set = null_mut();
        (s.fx.get_param_set)(effect, &mut set);
        let define = |kind: &CStr, name: &CStr, label: &CStr| {
            let mut p = null_mut();
            (s.param.define)(set, kind.as_ptr(), name.as_ptr(), &mut p);
            s.set_str(p, c"OfxPropLabel", 0, label);
            p
        };
        let point = |name: &CStr, label: &CStr, at: [f64; 2]| {
            let p = define(c"OfxParamTypeDouble2D", name, label);
            s.set_str(
                p,
                c"OfxParamPropDoubleType",
                0,
                c"OfxParamDoubleTypeXYAbsolute",
            );
            s.set_str(
                p,
                c"OfxParamPropDefaultCoordinateSystem",
                0,
                c"OfxParamCoordinatesNormalised",
            );
            for (i, v) in at.into_iter().enumerate() {
                s.set_dbl(p, c"OfxParamPropDefault", i as c_int, v);
            }
        };
        match k {
            _ if is_judge(k) => {
                let p = define(c"OfxParamTypeChoice", c"rule", c"Rule");
                for (i, r) in RULES.iter().enumerate() {
                    s.set_str(p, c"OfxParamPropChoiceOption", i as c_int, r);
                }
                s.set_int(
                    p,
                    c"OfxParamPropDefault",
                    0,
                    k.saturating_sub(JUDGES) as c_int,
                );
            }
            // A quarter of the width to the right of the picture.
            REACH => point(c"reach", c"Reach", [1.25, 0.5]),
            POSITION => point(c"at", c"At", POINT),
            SIZE | HEIGHT => {
                let (ty, at) = size(k);
                let p = define(c"OfxParamTypeDouble", c"size", c"Size");
                s.set_str(p, c"OfxParamPropDoubleType", 0, ty);
                let system = c"OfxParamPropDefaultCoordinateSystem";
                s.set_str(p, system, 0, c"OfxParamCoordinatesNormalised");
                s.set_dbl(p, c"OfxParamPropDefault", 0, at);
            }
            PICTURE | SAVE => {
                define(c"OfxParamTypeString", c"file", c"File");
            }
            _ => {}
        }
    }
    OK
}

// ---- values from the host --------------------------------------------------------------------

unsafe fn clip(effect: Effect, name: &CStr) -> Clip {
    let mut c = null_mut();
    unsafe { (suites().fx.clip_get_handle)(effect, name.as_ptr(), &mut c, null_mut()) };
    c
}

unsafe fn param(effect: Effect, name: &CStr) -> Param {
    let s = suites();
    let (mut set, mut p) = (null_mut(), null_mut());
    unsafe {
        (s.fx.get_param_set)(effect, &mut set);
        (s.param.get_handle)(set, name.as_ptr(), &mut p, null_mut());
    }
    p
}

unsafe fn text_param(effect: Effect, name: &CStr, time: f64) -> String {
    let mut text: *const c_char = null();
    unsafe {
        (suites().param.get_value_at_time)(
            param(effect, name),
            time,
            &mut text as *mut *const c_char,
        );
        if text.is_null() {
            String::new()
        } else {
            CStr::from_ptr(text).to_string_lossy().into_owned()
        }
    }
}

unsafe fn point_param(effect: Effect, name: &CStr, time: f64) -> [f64; 2] {
    let (mut x, mut y) = (f64::NAN, f64::NAN);
    unsafe {
        (suites().param.get_value_at_time)(
            param(effect, name),
            time,
            &mut x as *mut f64,
            &mut y as *mut f64,
        )
    };
    [x, y]
}

unsafe fn dbl_param(effect: Effect, name: &CStr, time: f64) -> f64 {
    let mut v = f64::NAN;
    unsafe {
        (suites().param.get_value_at_time)(param(effect, name), time, &mut v as *mut f64);
    }
    v
}

/// The effect's duration in frames and its frame rate.
unsafe fn lasts(effect: Effect) -> [f64; 2] {
    let s = suites();
    unsafe {
        let mut p = null_mut();
        (s.fx.get_property_set)(effect, &mut p);
        [
            c"OfxImageEffectInstancePropEffectDuration",
            c"OfxImageEffectPropFrameRate",
        ]
        .map(|name| s.get_dbl(p, name, 0).unwrap_or(-1.0))
    }
}

/// The picture's area: x, y, width and height, canonical.
unsafe fn project(effect: Effect) -> [f64; 4] {
    let s = suites();
    unsafe {
        let mut p = null_mut();
        (s.fx.get_property_set)(effect, &mut p);
        let get = |key, i, d| s.get_dbl(p, key, i).unwrap_or(d);
        let (offset, size) = (
            c"OfxImageEffectPropProjectOffset",
            c"OfxImageEffectPropProjectSize",
        );
        [
            get(offset, 0, 0.0),
            get(offset, 1, 0.0),
            get(size, 0, 0.0),
            get(size, 1, 0.0),
        ]
    }
}

unsafe fn reach_rod(effect: Effect, in_args: Props, out_args: Props) -> Status {
    let s = suites();
    unsafe {
        let time = s.get_dbl(in_args, c"OfxPropTime", 0).unwrap_or(0.0);
        let mut r = RectD::default();
        if (s.fx.clip_get_region_of_definition)(clip(effect, c"Source"), time, &mut r) != OK {
            return FAILED;
        }
        let [x, y] = point_param(effect, c"reach", time);
        for (i, v) in [r.x1.min(x), r.y1.min(y), r.x2.max(x), r.y2.max(y)]
            .into_iter()
            .enumerate()
        {
            s.set_dbl(
                out_args,
                c"OfxImageEffectPropRegionOfDefinition",
                i as c_int,
                v,
            );
        }
    }
    OK
}

// ---- images ----------------------------------------------------------------------------------

/// A float RGBA image fetched from a clip; released on drop.
struct Img {
    props: Props,
    data: *mut u8,
    row_bytes: isize,
    /// Pixel bounds `[x1, y1, x2, y2)`, y up.
    bounds: [i32; 4],
    straight: bool,
}

impl Img {
    unsafe fn fetch(clip: Clip, time: f64) -> Option<Img> {
        let s = suites();
        unsafe {
            let mut props = null_mut();
            if (s.fx.clip_get_image)(clip, time, null(), &mut props) != OK || props.is_null() {
                return None;
            }
            let data = s.get_ptr(props, c"OfxImagePropData").unwrap_or(null_mut()) as *mut u8;
            let row_bytes = s.get_int(props, c"OfxImagePropRowBytes", 0).unwrap_or(0) as isize;
            let mut bounds = [0; 4];
            for (i, b) in bounds.iter_mut().enumerate() {
                *b = s
                    .get_int(props, c"OfxImagePropBounds", i as c_int)
                    .unwrap_or(0);
            }
            let straight = s
                .get_string(props, c"OfxImageEffectPropPreMultiplication")
                .as_deref()
                == Some("OfxImageAlphaUnPremultiplied");
            let rgba = s
                .get_string(props, c"OfxImageEffectPropComponents")
                .as_deref()
                == Some("OfxImageComponentRGBA");
            // Dropping releases the image, also when there is no pixel data.
            let img = Img {
                props,
                data,
                row_bytes,
                bounds,
                straight,
            };
            (!data.is_null() && rgba).then_some(img)
        }
    }

    fn ptr(&self, x: i32, y: i32) -> Option<*mut [f32; 4]> {
        let b = self.bounds;
        if x < b[0] || x >= b[2] || y < b[1] || y >= b[3] {
            return None;
        }
        let off = (y - b[1]) as isize * self.row_bytes + (x - b[0]) as isize * 16;
        Some(unsafe { self.data.offset(off) as *mut [f32; 4] })
    }

    /// Transparent black outside the bounds.
    fn get(&self, x: i32, y: i32) -> [f32; 4] {
        self.ptr(x, y)
            .map_or([0.0; 4], |p| unsafe { p.read_unaligned() })
    }

    /// Premultiplied, whichever way the host says the image is.
    fn premultiplied(&self, x: i32, y: i32) -> [f32; 4] {
        let c = self.get(x, y);
        if self.straight {
            [c[0] * c[3], c[1] * c[3], c[2] * c[3], c[3]]
        } else {
            c
        }
    }

    fn set(&self, x: i32, y: i32, v: [f32; 4]) {
        if let Some(p) = self.ptr(x, y) {
            unsafe { p.write_unaligned(v) }
        }
    }
}

impl Drop for Img {
    fn drop(&mut self) {
        unsafe { (suites().fx.clip_release_image)(self.props) };
    }
}

// ---- render ----------------------------------------------------------------------------------

/// Where a pixel's centre is, as a fraction of the picture.
struct Grid {
    project: [f64; 4],
    scale: [f64; 2],
}

impl Grid {
    fn at(&self, x: i32, y: i32) -> [f64; 2] {
        [0, 1].map(|i| {
            ((f64::from([x, y][i]) + 0.5) / self.scale[i] - self.project[i]) / self.project[i + 2]
        })
    }
    /// The picture in pixels: `[x1, y1, x2, y2)`.
    fn pixels(&self) -> [i32; 4] {
        let p = self.project;
        [
            p[0] * self.scale[0],
            p[1] * self.scale[1],
            (p[0] + p[2]) * self.scale[0],
            (p[1] + p[3]) * self.scale[1],
        ]
        .map(|v| v.round() as i32)
    }
}

/// `Pattern`'s pixel at `[u, v]` of the picture in frame `t`: red says how far right, green how far up,
/// and blue which frame, in sixteenths.
fn pattern([u, v]: [f64; 2], t: f64) -> [f32; 4] {
    [
        u as f32,
        v as f32,
        (t.round().rem_euclid(16.0) / 16.0) as f32,
        1.0,
    ]
}

/// How far `[u, v]` is outside (above 0) or inside the square around `Position`'s point, in picture heights.
fn from_square([u, v]: [f64; 2], at: [f64; 2], aspect: f64) -> f64 {
    ((u - at[0]).abs() * aspect).max((v - at[1]).abs()) - HALF
}

fn white(on: bool) -> [f32; 4] {
    let v = f32::from(on);
    [v, v, v, 1.0]
}

type Pixel<'a> = Box<dyn Fn(i32, i32) -> [f32; 4] + 'a>;

/// `picture`, or black.
fn only_if<'a>(good: bool, picture: impl Fn(i32, i32) -> [f32; 4] + 'a) -> Pixel<'a> {
    Box::new(move |x, y| {
        if good {
            picture(x, y)
        } else {
            [0.0, 0.0, 0.0, 1.0]
        }
    })
}

unsafe fn render(k: usize, effect: Effect, in_args: Props) -> Status {
    let s = suites();
    unsafe {
        let time = s.get_dbl(in_args, c"OfxPropTime", 0).unwrap_or(0.0);
        let mut win = [0; 4];
        for (i, w) in win.iter_mut().enumerate() {
            *w = s
                .get_int(in_args, c"OfxImageEffectPropRenderWindow", i as c_int)
                .unwrap_or(0);
        }
        let scale = [0, 1].map(|i| {
            s.get_dbl(in_args, c"OfxImageEffectPropRenderScale", i)
                .unwrap_or(1.0)
        });
        let Some(out) = Img::fetch(clip(effect, c"Output"), time) else {
            return FAILED;
        };
        let grid = Grid {
            project: project(effect),
            scale,
        };
        let source = |t| {
            if k == PATTERN || k == PICTURE {
                None
            } else {
                Img::fetch(clip(effect, c"Source"), t)
            }
        };
        // A host may skip asking whether `Hold` is the same as another frame, so it draws that frame as well.
        let src = source(match k {
            PREVIOUS => time - 1.0,
            HOLD => held(time),
            _ => time,
        });
        let through = |x, y| src.as_ref().map_or([0.0; 4], |i| i.get(x, y));

        let pixel: Pixel = match k {
            PATTERN => Box::new(|x, y| pattern(grid.at(x, y), time)),
            _ if is_judge(k) => {
                let mut rule: c_int = 0;
                (s.param.get_value_at_time)(param(effect, c"rule"), time, &mut rule as *mut c_int);
                let pass = judge(rule as usize, src.as_ref(), &grid, time);
                Box::new(move |_, _| {
                    if pass {
                        [0.0, 1.0, 0.0, 1.0]
                    } else {
                        [1.0, 0.0, 0.0, 1.0]
                    }
                })
            }
            ALPHA => Box::new(|_, _| STRAIGHT),
            PICTURE => {
                let Some(row) = picture(&text_param(effect, c"file", time), &grid, time) else {
                    return FAILED;
                };
                Box::new(row)
            }
            SAVE => {
                let file = text_param(effect, c"file", time);
                if save(&file, src.as_ref(), &grid).is_none() {
                    return FAILED;
                }
                Box::new(through)
            }
            POSITION => {
                let [x, y] = point_param(effect, c"at", time);
                let p = grid.project;
                let at = [(x - p[0]) / p[2], (y - p[1]) / p[3]];
                let grid = &grid;
                Box::new(move |x, y| white(from_square(grid.at(x, y), at, p[2] / p[3]) < 0.0))
            }
            SIZE | HEIGHT => {
                let whole = grid.project[if k == SIZE { 2 } else { 3 }];
                let off = dbl_param(effect, c"size", time) - size(k).1 * whole;
                only_if(off.abs() < 0.01, through)
            }
            LASTS => {
                let told = [0, 1].map(|i| f64::from_bits(TOLD[i].load(Ordering::SeqCst)));
                only_if(told == lasts(effect), through)
            }
            _ => Box::new(through),
        };
        for y in win[1]..win[3] {
            for x in win[0]..win[2] {
                out.set(x, y, pixel(x, y));
            }
        }
    }
    OK
}

/// The picture in `file` (premultiplied float RGBA, top row first), moved 3 pixels to the right each frame.
fn picture(file: &str, grid: &Grid, time: f64) -> Option<impl Fn(i32, i32) -> [f32; 4] + use<>> {
    let [x1, y1, x2, y2] = grid.pixels();
    let (w, h) = (x2 - x1, y2 - y1);
    let bytes = std::fs::read(file).ok()?;
    if w <= 0 || h <= 0 || bytes.len() != (w * h) as usize * 16 {
        return None;
    }
    let moved = time.round() as i32 * 3;
    Some(move |x: i32, y: i32| {
        if y < y1 || y >= y2 || x < x1 || x >= x2 {
            return [0.0; 4];
        }
        let at = ((y2 - 1 - y) * w + (x - x1 - moved).rem_euclid(w)) as usize * 16;
        [0, 4, 8, 12].map(|i| {
            let v = bytes
                .get(at + i..at + i + 4)
                .and_then(|b| b.try_into().ok());
            v.map_or(0.0, f32::from_ne_bytes)
        })
    })
}

/// Saves `src` the way [`picture`] reads it, premultiplied. No source is all transparent.
fn save(file: &str, src: Option<&Img>, grid: &Grid) -> Option<()> {
    let [x1, y1, x2, y2] = grid.pixels();
    let mut bytes = Vec::with_capacity(((x2 - x1) * (y2 - y1)).max(0) as usize * 16);
    for y in (y1..y2).rev() {
        for x in x1..x2 {
            for v in src.map_or([0.0; 4], |s| s.premultiplied(x, y)) {
                bytes.extend(v.to_ne_bytes());
            }
        }
    }
    std::fs::write(file, bytes).ok()
}

/// Compares the picture `src` with what `rule` should have made of the pattern, and reports.
unsafe fn judge(rule: usize, src: Option<&Img>, grid: &Grid, time: f64) -> bool {
    let name = RULES.get(rule).map_or("?", |r| r.to_str().unwrap_or("?"));
    let area = grid.pixels();
    let aspect = grid.project[2] / grid.project[3];
    let (mut wrong, mut total, mut worst, mut first) = (0u64, 0u64, 0.0f32, String::from("null"));
    if let Some(src) = src {
        for y in area[1]..area[3] {
            for x in area[0]..area[2] {
                let at = grid.at(x, y);
                let want = match rule + PLAIN {
                    PLAIN | REACH => pattern(at, time),
                    ALPHA => [
                        STRAIGHT[0] * STRAIGHT[3],
                        STRAIGHT[1] * STRAIGHT[3],
                        STRAIGHT[2] * STRAIGHT[3],
                        STRAIGHT[3],
                    ],
                    HOLD => pattern(at, held(time)),
                    PREVIOUS => pattern(at, time - 1.0),
                    POSITION => {
                        let d = from_square(at, POINT, aspect);
                        // The edge can be a pixel off.
                        if d.abs() * grid.project[3] * grid.scale[1] < 1.5 {
                            continue;
                        }
                        white(d < 0.0)
                    }
                    _ => [f32::NAN; 4],
                };
                let got = src.premultiplied(x, y);
                let off = (0..4)
                    .map(|i| (got[i] - want[i]).abs())
                    .fold(
                        0.0,
                        |a: f32, b| if b.is_nan() { f32::MAX } else { a.max(b) },
                    );
                total += 1;
                worst = worst.max(off);
                if off > TOLERANCE {
                    if wrong == 0 {
                        first = format!(
                            r#"{{"x":{x},"y":{y},"got":{},"want":{}}}"#,
                            list(got),
                            list(want)
                        );
                    }
                    wrong += 1;
                }
            }
        }
    }
    let pass = total > 0 && wrong == 0;
    let host = unsafe { HOST.load(Ordering::SeqCst).as_ref() }
        .and_then(|h| unsafe { suites().get_string(h.host, c"OfxPropName") })
        .unwrap_or_default();
    let line = format!(
        "{{\"host\":\"{}\",\"rule\":\"{name}\",\"pass\":{pass},\"wrong\":{wrong},\"of\":{total},\"worst\":{worst:.4},\"first\":{first},\"time\":{time},\"size\":[{},{}],\"scale\":{},\"input\":{},\"host_temporal\":{}}}\n",
        host.replace(['"', '\\'], "_"),
        area[2] - area[0],
        area[3] - area[1],
        grid.scale[0],
        src.map_or("null".to_string(), |s| format!(
            "{{\"bounds\":{:?},\"straight\":{}}}",
            s.bounds, s.straight
        )),
        host_temporal(),
    );
    let path = std::env::var_os("OFX_HOST_TESTS_REPORT").map_or_else(
        || std::env::temp_dir().join("ofx-host-tests.jsonl"),
        Into::into,
    );
    if let Ok(mut f) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
    {
        let _ = f.write_all(line.as_bytes());
    }
    pass
}

/// Whether the host says it gives effects frames from other times.
fn host_temporal() -> bool {
    let host = unsafe { HOST.load(Ordering::SeqCst).as_ref() };
    host.is_some_and(|h| unsafe { suites().get_int(h.host, c"OfxImageEffectPropTemporalClipAccess", 0) } == Some(1))
}

/// As JSON, which has no NaN or infinity.
fn list(v: [f32; 4]) -> String {
    let v = v.map(|v| {
        if v.is_finite() {
            format!("{v:.4}")
        } else {
            "null".into()
        }
    });
    format!("[{}]", v.join(","))
}
