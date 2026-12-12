//! Identify safe Workbench entry pages before using game input.
use anyhow::{bail, ensure, Result};
use image::{imageops, GrayImage, RgbImage};
use std::{borrow::Cow, path::Path, sync::OnceLock, time::{Duration, Instant}};
use yas::{ocr::ImageToText, utils::sleep};

use crate::scanner::common::{
    backpack_scanner::parse_item_count_text,
    game_controller::GenshinGameController,
};

pub fn supported_client(width: i32, height: i32) -> bool {
    width > 0 && height > 0 && i64::from(width) * 9 == i64::from(height) * 16
}

/// Only fixed-layout Workbench observers use this view. GOODScanner's grid,
/// item OCR and mouse controller already scale physical client coordinates.
pub fn reference_frame(frame: &RgbImage) -> Result<Cow<'_, RgbImage>> {
    let (w, h) = frame.dimensions();
    ensure!(supported_client(w as i32, h as i32), "Expected a 16:9 game client, got {w}x{h}");
    if (w,h) == (1920,1080) {
        return Ok(Cow::Borrowed(frame));
    }
    let image = if w % 1920 == 0 {
        imageops::thumbnail(frame,1920,1080)
    } else {
        imageops::resize(frame,1920,1080,imageops::FilterType::Triangle)
    };
    Ok(Cow::Owned(image))
}

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum Page {
    World,
    ArtifactBag(i32, i32),
    OtherBag,
    Character,
    EquipmentList,
    ArtifactDetail,
    SetFilter,
    Filter,
    MaterialSettings,
    Events,
    PaimonMenu,
    MenuClose,
    MenuBack,
    Protected,
    Uncertain,
}

struct Icon {
    image: GrayImage,
    x: u32,
    y: u32,
    min_mean: f32,
}

impl Icon {
    fn new(bytes: &[u8], x: u32, y: u32, min_mean: f32) -> Self {
        Self { image: image::load_from_memory(bytes).expect("bundled entry icon").to_luma8(), x, y, min_mean }
    }

    fn matches(&self, frame: &RgbImage) -> bool {
        self.matches_at(frame, self.min_mean, 0.82)
    }

    fn matches_at(&self, frame: &RgbImage, min_mean: f32, correlation: f32) -> bool {
        // Small local search to tolerate rounding and slight shifts in the HUD.
        let width = self.image.width();
        let height = self.image.height();
        let crop = imageops::crop_imm(frame, self.x - 5, self.y - 5, width + 10, height + 10).to_image();
        let region = image::DynamicImage::ImageRgb8(crop).into_luma8();
        let n = (width * height) as f32;
        let template_mean = self.image.as_raw().iter().map(|&p| p as f32).sum::<f32>() / n;
        let template_var = self.image.as_raw().iter().map(|&p| (p as f32 - template_mean).powi(2)).sum::<f32>();
        for dy in 0..=10 {
            for dx in 0..=10 {
                let mut sum = 0.;
                let mut squares = 0.;
                let mut dot = 0.;
                for (x, y, t) in self.image.enumerate_pixels() {
                    let p = region.get_pixel(x + dx, y + dy)[0] as f32;
                    sum += p;
                    squares += p * p;
                    dot += p * (t[0] as f32 - template_mean);
                }
                let mean = sum / n;
                let var = squares - sum * mean;
                if mean >= min_mean && var > 0. && dot >= correlation * (var * template_var).sqrt() {
                    return true;
                }
            }
        }
        false
    }
}

struct Icons {
    paimon: Icon,
    world_bag: Icon,
    bag_header: Icon,
    artifact_tab: Icon,
    close: Icon,
    event_close: Icon,
    back: Icon,
}

fn icons() -> &'static Icons {
    static ICONS: OnceLock<Icons> = OnceLock::new();
    ICONS.get_or_init(|| Icons {
        paimon: Icon::new(include_bytes!("workbench-entry-assets/paimon.png"),39,35,88.),
        world_bag: Icon::new(include_bytes!("workbench-entry-assets/world-bag.png"),1749,27,110.),
        bag_header: Icon::new(include_bytes!("workbench-entry-assets/bag-header.png"),55,38,95.),
        artifact_tab: Icon::new(include_bytes!("workbench-entry-assets/artifact-tab.png"),652,26,100.),
        close: Icon::new(include_bytes!("workbench-entry-assets/close.png"),1830,34,110.),
        event_close: Icon::new(include_bytes!("workbench-entry-assets/close.png"),1830,142,110.),
        back: Icon::new(include_bytes!("workbench-entry-assets/back.png"),1830,34,110.),
    })
}

fn read(frame: &RgbImage, ocr: &dyn ImageToText<RgbImage>, rect: (u32,u32,u32,u32)) -> String {
    let (x,y,w,h) = rect;
    ocr.image_to_text(&imageops::crop_imm(frame,x,y,w,h).to_image(),false).unwrap_or_default()
}

fn label(frame: &RgbImage, ocr: &dyn ImageToText<RgbImage>, rect: (u32,u32,u32,u32)) -> String {
    read(frame,ocr,rect).chars().filter(|c| ('\u{4e00}'..='\u{9fff}').contains(c)).collect()
}

fn selection(frame: &RgbImage, ocr: &dyn ImageToText<RgbImage>) -> bool {
    label(frame,ocr,(1640,25,115,45)) == "对比"
        && (label(frame,ocr,(1470,25,145,45)) == "圣遗物推荐"
            || matches!(label(frame,ocr,(160,984,302,47)).as_str(),"套装筛选"|"套装筛选生效中"))
        && matches!(label(frame,ocr,(1705,982,140,55)).as_str(),"强化"|"重塑")
        && matches!(label(frame,ocr,(1520,990,100,35)).as_str(),"装备"|"替换"|"卸下")
}

fn tray_occupied_or_unknown(frame: &RgbImage, ocr: &dyn ImageToText<RgbImage>) -> bool {
    let count = read(frame,ocr,(1410,688,270,51));
    let action = label(frame,ocr,(1690,994,132,45));
    if action == "强化" || count.contains("装备强化消耗") {
        // A level-up can leave selected fodder even before a journal exists.
        // A missing or contradictory tray count is not an empty tray.
        return super::workbench_enhance::count(&count) != Some(0)
            || super::workbench_enhance::visible_materials(frame,0).is_err();
    }
    false
}

fn dialog(frame: &RgbImage, ocr: &dyn ImageToText<RgbImage>) -> Page {
    if label(frame,ocr,(870,276,190,55)) == "放入设置"
        && label(frame,ocr,(601,366,526,48)) == "开启阶段放入功能" {
        return Page::MaterialSettings;
    }
    if label(frame,ocr,(936,834,72,45)) == "确认"
        || label(frame,ocr,(1030,728,300,56)) == "确认"
        || label(frame,ocr,(1030,670,230,58)) == "确认" {
        return Page::Protected;
    }
    Page::Uncertain
}

pub fn identify(frame: &RgbImage, ocr: &dyn ImageToText<RgbImage>) -> Page {
    let Ok(view) = reference_frame(frame) else { return Page::Uncertain; };
    let frame = view.as_ref();
    let icons = icons();
    // A bright sky can wash out the white bag icon. Require a sharper Paimon
    // match for this high-luminance variant and still reject any open dialog.
    if icons.paimon.matches(frame) && (icons.world_bag.matches(frame)
        || (icons.paimon.matches_at(frame,150.,0.94) && icons.world_bag.matches_at(frame,225.,0.72))) {
        return match dialog(frame,ocr) {
            Page::Uncertain => Page::World,
            other => other,
        };
    }
    let close = icons.close.matches(frame);
    let back = !close && icons.back.matches(frame);
    // The drawer can cover the bag header or appear alone over the world
    // during a transition. Never use the reset/apply buttons to dismiss it.
    if !back && label(frame,ocr,(20,22,230,50)) == "圣遗物筛选" {
        return if label(frame,ocr,(437,992,105,53)) == "确认"
            && label(frame,ocr,(135,992,105,53)) == "重置" {
            Page::Filter
        } else { Page::Uncertain };
    }
    if !close && !back {
        let modal = dialog(frame,ocr);
        if modal != Page::Uncertain { return modal; }
        if icons.event_close.matches(frame) && label(frame,ocr,(121,133,130,45)) == "活动一览" {
            return Page::Events;
        }
        // Only static menu labels, never the player's name, ID or profile.
        if label(frame,ocr,(298,437,110,38)) == "队伍配置"
            && label(frame,ocr,(471,437,75,38)) == "好友"
            && label(frame,ocr,(158,719,81,40)) == "背包"
            && label(frame,ocr,(470,719,80,40)) == "地图" {
            return Page::PaimonMenu;
        }
        return Page::Uncertain;
    }
    if close && icons.bag_header.matches(frame) {
        let heading = label(frame,ocr,(125,25,145,45));
        if heading == "圣遗物" && icons.artifact_tab.matches(frame) {
            let count = read(frame,ocr,(1545,28,263,41));
            if let Ok((n,cap)) = parse_item_count_text(&count) {
                if n > 0 && cap > 0 { return Page::ArtifactBag(n,cap); }
            }
        }
        if matches!(heading.as_str(),"武器"|"角色培养素材"|"食物"|"材料"|"小道具"|"任务"|"贵重道具"|"摆设") {
            return Page::OtherBag;
        }
        // Do not mistake an unreadable inventory count for another menu.
        return Page::Uncertain;
    }
    if close && label(frame,ocr,(140,14,180,35)) == "圣遗物套装筛选" {
        return if label(frame,ocr,(1680,994,140,49)) == "确认筛选" {
            Page::SetFilter
        } else { Page::Uncertain };
    }
    if close
        && label(frame,ocr,(137,126,123,51)) == "属性"
        && label(frame,ocr,(132,200,130,48)) == "武器"
        && label(frame,ocr,(132,272,150,46)) == "圣遗物"
    {
        return Page::Character;
    }
    if back && selection(frame,ocr) { return Page::EquipmentList; }
    if back {
        // The manual material picker obscures the title and left tabs, but
        // the tray is still present. Check it before any generic back path.
        if tray_occupied_or_unknown(frame,ocr) { return Page::Protected; }
        let slot = label(frame,ocr,(137,29,87,35));
        let artifact = matches!(slot.as_str(),"生之花"|"死之羽"|"时之沙"|"空之杯"|"理之冠");
        let details = label(frame,ocr,(105,123,130,56)) == "详情";
        let level = label(frame,ocr,(105,190,145,62)) == "强化";
        if artifact || level {
            return if artifact && details && level { Page::ArtifactDetail } else { Page::Uncertain };
        }
    }
    // A normal, fully lit game close/back button allows only a reversible Escape.
    // Never click a partly recognised menu or send Enter to clear a prompt.
    match dialog(frame,ocr) {
        Page::Uncertain if close && icons.close.matches_at(frame,125.,0.94) => Page::MenuClose,
        Page::Uncertain if back && icons.back.matches_at(frame,145.,0.94) => Page::MenuBack,
        page => page,
    }
}

#[derive(Clone, Copy, Debug)]
pub enum Goal { Bag, ReopenBag, Character, World }

#[derive(Debug, PartialEq, Clone, Copy)]
enum Action { Done, Back, Close, Escape, OpenBag, ArtifactTab, OpenCharacter, Stop }

fn next(page: Page, goal: Goal, reopen: bool, pending: bool) -> Action {
    use Action::*;
    use Page::*;
    if pending && matches!(page,ArtifactDetail | MaterialSettings | SetFilter | Filter | Events | PaimonMenu | MenuClose | MenuBack) {
        return Stop;
    }
    if let ArtifactBag(_,_) = page {
        if matches!(goal,Goal::Bag) || matches!(goal,Goal::ReopenBag) && !reopen {
            return Done;
        }
    }
    if page == Character && matches!(goal,Goal::Character) || page == World && matches!(goal,Goal::World) {
        return Done;
    }
    match page {
        World => if matches!(goal, Goal::Character) { OpenCharacter } else { OpenBag },
        OtherBag if matches!(goal, Goal::Bag | Goal::ReopenBag) => ArtifactTab,
        ArtifactBag(_,_) | OtherBag | Character => Close,
        EquipmentList | ArtifactDetail => Back,
        SetFilter | Filter | MaterialSettings | Events | PaimonMenu | MenuClose | MenuBack => Escape,
        Protected | Uncertain => Stop,
    }
}

fn arrived(action: Action, before: Page, after: Page) -> bool {
    match action {
        Action::Close => after == Page::World,
        Action::OpenBag => matches!(after, Page::ArtifactBag(_, _) | Page::OtherBag),
        Action::ArtifactTab => matches!(after, Page::ArtifactBag(_, _)),
        Action::OpenCharacter => after == Page::Character,
        Action::Back if before == Page::EquipmentList => after == Page::Character,
        Action::Back => matches!(after, Page::ArtifactBag(_, _) | Page::OtherBag | Page::Character | Page::EquipmentList),
        Action::Escape => match before {
            Page::SetFilter => matches!(after, Page::Filter | Page::EquipmentList | Page::ArtifactBag(_, _)),
            Page::Filter => matches!(after, Page::ArtifactBag(_, _)),
            Page::MaterialSettings => after == Page::ArtifactDetail,
            Page::Events => matches!(after, Page::World | Page::PaimonMenu),
            Page::PaimonMenu => after == Page::World,
            Page::MenuClose | Page::MenuBack => after != before && !matches!(after, Page::Uncertain | Page::Protected),
            _ => false,
        },
        Action::Done | Action::Stop => false,
    }
}

fn enhancement_pending() -> bool {
    if std::env::var_os("WORKBENCH_ENHANCE_DIR")
        .is_some_and(|root| std::path::PathBuf::from(root).join("pending.json").is_file())
    {
        return true;
    }
    let Some(stop) = std::env::var_os("WORKBENCH_STOP_FILE").map(std::path::PathBuf::from) else {
        return false;
    };
    let Some(runtime) = stop.parent() else { return true; };
    if runtime.join("dust-hand-pending.json").is_file() { return true; }
    let active = match std::fs::read(runtime.join("active-run.json")) {
        Ok(raw) => raw,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return false,
        Err(_) => return true,
    };
    let Ok(active) = serde_json::from_slice::<serde_json::Value>(&active) else { return true; };
    active["run_directory"].as_str().is_none_or(|dir| Path::new(dir).join("pending.json").is_file())
}

pub fn navigate(ctrl: &mut GenshinGameController, ocr: &dyn ImageToText<RgbImage>,
                goal: Goal) -> Result<Page> {
    let mut reopen = matches!(goal,Goal::ReopenBag);
    let mut frame = ctrl.capture_game()?;
    let mut page = identify(&frame,ocr);
    // Require a stable observation before rejecting an entrance that may be animating.
    for _ in 0..3 {
        if page != Page::Uncertain { break; }
        sleep(100);
        frame = ctrl.capture_game()?;
        page = identify(&frame,ocr);
    }
    let mut route = Vec::new();
    let mut visited = Vec::new();
    const MAX_STEPS: usize = 8;
    for step in 0..=MAX_STEPS {
        ensure!(!ctrl.check_rmb(),"Entry navigation cancelled");
        let action = next(page,goal,reopen,enhancement_pending());
        if action == Action::Done { return Ok(page); }
        if step == MAX_STEPS || action == Action::Stop { break; }
        if visited.contains(&(page,action)) {
            route.push(format!("navigation loop at {page:?}"));
            break;
        }
        // Recheck the HUD after a menu fades out. Opening a bag during the
        // transition can lose the key even when the first icon is visible.
        if action == Action::Escape || (page == Page::World && !visited.is_empty()) {
            sleep(140);
            frame = ctrl.capture_game()?;
            let stable = identify(&frame,ocr);
            if stable != page {
                route.push(format!("no key sent: {page:?} changed to {stable:?}"));
                page = stable;
                continue;
            }
            ensure!(!ctrl.check_rmb(),"Entry navigation cancelled");
            if next(page,goal,reopen,enhancement_pending()) != action { break; }
        }
        visited.push((page,action));
        log::info!("[entry] {:?} -> {:?} for {:?}",page,action,goal);
        route.push(format!("{page:?} -> {action:?}"));
        match action {
            Action::Close => ctrl.click_at(1840.,48.),
            Action::Back if page == Page::ArtifactDetail => ctrl.click_at(1840.,48.),
            Action::Back | Action::Escape => ctrl.key_press(enigo::Key::Escape),
            Action::OpenBag => { ctrl.key_press(enigo::Key::Layout('b')); reopen = false; }
            Action::ArtifactTab => { ctrl.click_at(675.,50.); reopen = false; }
            Action::OpenCharacter => ctrl.key_press(enigo::Key::Layout('c')),
            _ => unreachable!(),
        }
        sleep(350);
        let deadline = Instant::now()+Duration::from_millis(1400);
        let mut changed = false;
        let mut observed = Page::Uncertain;
        while Instant::now()<deadline {
            ensure!(!ctrl.check_rmb(),"Entry navigation cancelled");
            frame = ctrl.capture_game()?;
            observed = identify(&frame,ocr);
            if observed == Page::Protected { break; }
            if arrived(action,page,observed) {
                page = observed;
                changed = true;
                break;
            }
            sleep(130);
        }
        if !changed {
            route.push(format!("no confirmed transition; last observation {observed:?}"));
            page = observed;
            break;
        }
    }
    let job = std::env::var("WORKBENCH_ACTIVE_JOB").ok()
        .and_then(|s|uuid::Uuid::parse_str(&s).ok()).map(|v|v.to_string());
    if let Some(job) = job {
        let dir = Path::new("failures").join(format!("entry-{job}"));
        let _ = std::fs::create_dir_all(&dir);
        let _ = frame.save(dir.join("frame.png"));
        let _ = std::fs::write(dir.join("observations.json"),serde_json::to_vec_pretty(
            &serde_json::json!({"lastPage":format!("{page:?}"),"goal":format!("{goal:?}"),"route":route})).unwrap_or_default());
    }
    if page == Page::Protected { bail!("Entry protected confirmation or material tray"); }
    if enhancement_pending() { bail!("Entry navigation blocked by unconfirmed enhancement"); }
    if matches!(page,Page::Filter | Page::SetFilter) { bail!("Entry filter panel is open; close it manually"); }
    bail!("Entry page unverified: {:?}; expected {:?}; steps: {:?}",page,goal,route)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn physical_clients_use_one_reference_geometry() {
        for (w,h) in [(1280,720),(1600,900),(1920,1080),(2560,1440),(3840,2160)] {
            assert!(supported_client(w,h));
        }
        for (w,h) in [(0,0),(-16,-9),(2160,3840),(3840,2159),(2560,1600)] {
            assert!(!supported_client(w,h));
        }
        let image = RgbImage::new(1920,1080);
        assert!(matches!(reference_frame(&image).unwrap(),Cow::Borrowed(_)));
        assert!(reference_frame(&RgbImage::new(1919,1080)).is_err());
    }
    #[test]
    fn routes_use_only_verified_pages() {
        assert_eq!(next(Page::Character,Goal::Bag,false,false),Action::Close);
        assert_eq!(next(Page::EquipmentList,Goal::Bag,false,false),Action::Back);
        assert_eq!(next(Page::World,Goal::Bag,false,false),Action::OpenBag);
        assert_eq!(next(Page::OtherBag,Goal::Bag,false,false),Action::ArtifactTab);
        assert_eq!(next(Page::ArtifactBag(10,2700),Goal::Bag,false,false),Action::Done);
        assert_eq!(next(Page::ArtifactBag(10,2700),Goal::ReopenBag,true,false),Action::Close);
        assert_eq!(next(Page::Character,Goal::Character,false,false),Action::Done);
        assert_eq!(next(Page::ArtifactBag(10,2700),Goal::Character,false,false),Action::Close);
        assert_eq!(next(Page::World,Goal::Character,false,false),Action::OpenCharacter);
    }
    #[test]
    fn pending_or_unidentified_pages_never_trigger_recovery_keys() {
        assert_eq!(next(Page::ArtifactDetail,Goal::Bag,false,true),Action::Stop);
        assert_eq!(next(Page::ArtifactBag(10,2700),Goal::ReopenBag,true,true),Action::Close);
        assert_eq!(next(Page::World,Goal::ReopenBag,true,true),Action::OpenBag);
        for page in [Page::Uncertain,Page::Protected] {
            assert_eq!(next(page,Goal::Bag,false,false),Action::Stop);
        }
        for page in [Page::Filter,Page::SetFilter,Page::MaterialSettings,Page::MenuClose,Page::MenuBack,
                     Page::PaimonMenu,Page::Events] {
            assert_eq!(next(page,Goal::Bag,false,true),Action::Stop);
        }
        assert_eq!(next(Page::Uncertain,Goal::World,false,false),Action::Stop);
        assert!(!arrived(Action::Close,Page::Character,Page::OtherBag));
        assert!(!arrived(Action::OpenCharacter,Page::World,Page::EquipmentList));
        assert!(arrived(Action::Back,Page::EquipmentList,Page::Character));
    }

    #[test]
    fn escape_requires_a_verified_parent_and_never_confirms() {
        use Page::*;
        let bag = ArtifactBag(123,2700);
        for (from,to) in [(SetFilter,Filter),(SetFilter,EquipmentList),(Filter,bag),
                          (MaterialSettings,ArtifactDetail),(MenuBack,MenuClose),(MenuClose,World)] {
            assert_eq!(next(from,Goal::Bag,false,false),Action::Escape);
            assert!(arrived(Action::Escape,from,to));
            for invalid in [from,Uncertain,Protected] { assert!(!arrived(Action::Escape,from,invalid)); }
        }
        assert!(!arrived(Action::Escape,SetFilter,World));
        assert!(!arrived(Action::Escape,Filter,Character));
        assert_eq!(next(World,Goal::Character,false,false),Action::OpenCharacter);
    }

    #[test]
    fn nested_routes_converge_to_the_requested_verified_target() {
        use Page::*;
        let bag = ArtifactBag(2000,2700);
        let routes = [
            (Goal::Bag, vec![SetFilter, Filter, bag]),
            (Goal::Bag, vec![Events, PaimonMenu, World, bag]),
            (Goal::Character, vec![PaimonMenu, World, Character]),
            (Goal::Character, vec![SetFilter, EquipmentList, Character]),
            (Goal::ReopenBag, vec![SetFilter, Filter, bag, World, OtherBag, bag]),
            (Goal::Bag, vec![MenuClose, MenuBack, MaterialSettings, ArtifactDetail, EquipmentList,
                             Character, World, OtherBag, bag]),
        ];
        for (goal,route) in routes {
            let mut reopen = matches!(goal, Goal::ReopenBag);
            for pair in route.windows(2) {
                let action = next(pair[0],goal,reopen,false);
                assert!(arrived(action,pair[0],pair[1]),"{:?} via {:?}",pair,action);
                if matches!(action, Action::OpenBag | Action::ArtifactTab) { reopen = false; }
            }
            assert_eq!(next(*route.last().unwrap(),goal,reopen,false),Action::Done);
        }
    }
}
