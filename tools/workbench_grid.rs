// Genshin packs filtered bag results in row-major order. On a short final
// scroll, the selected last card of the previous page stays highlighted.
// Its physical row identifies the overlap even with identical item icons.
fn workbench_card(frame: &RgbImage, scale: &CoordScaler, row: usize, col: usize) -> Option<bool> {
    let cx = 179.8 + 146.4 * col as f64;
    let cy = GRID_FIRST_Y + GRID_OFFSET_Y * row as f64;
    let mut detail = 0;
    // Sample the icon interior and card edges. Stay above the translucent
    // filter summary, which overlaps the bottom row at reference y=922.
    for dy in (-18..2).step_by(2) {
        for dx in (-68..67).step_by(3) {
            let x = cx + dx as f64;
            let y = cy + dy as f64;
            let p = pixel_rgb(frame,scale,(x,y));
            let right = pixel_rgb(frame,scale,(x+3.,y));
            let below = pixel_rgb(frame,scale,(x,y+2.));
            if (0..3).any(|i| p[i].abs_diff(right[i]) >= 35 || p[i].abs_diff(below[i]) >= 35) {
                detail += 1;
                if detail >= 12 { return Some(true); }
            }
        }
    }
    if detail <= 2 { Some(false) } else { None }
}

/// A clamped bottom page can genuinely sit one icon spacing lower. Resolve the
/// two calibration hypotheses using the ivory band beside the level text.
pub(crate) fn workbench_grid_offset(frame: &RgbImage, scale: &CoordScaler, raw: f64, corrected: f64) -> f64 {
    if raw == corrected { return raw; }
    let votes = |offset: f64| {
        let mut cards = 0;
        for row in 0..GRID_ROWS-1 {
            let y = 252.65 + 175.2 * row as f64 + offset;
            for col in 0..GRID_COLS {
                let x = 179.8 + 146.4 * col as f64;
                let mut matching = 0;
                for dx in [-40.,40.] {
                    for dy in [56.,61.,67.,70.] {
                        let [r,g,b] = pixel_rgb(frame,scale,(x+dx,y+dy));
                        if r.abs_diff(233)<9 && g.abs_diff(229)<9 && b.abs_diff(220)<9 {
                            matching += 1;
                        }
                    }
                }
                if matching >= 6 { cards += 1; }
            }
        }
        cards
    };
    let raw_votes = votes(raw);
    if raw_votes >= 8 && raw_votes > 2 * votes(corrected) { raw } else { corrected }
}

fn workbench_selected_last_column(frame: &RgbImage, scale: &CoordScaler, row: usize) -> bool {
    let cx = 179.8 + 146.4 * (GRID_COLS-1) as f64;
    let cy = GRID_FIRST_Y + GRID_OFFSET_Y * row as f64;
    // Require both narrow, bright vertical selection rails and contrast with
    // the card. A pale scene behind an empty cell cannot mark a selected row.
    [-1.,1.].into_iter().all(|dir| {
        (63..=69).any(|distance| {
            let x = cx + dir * distance as f64;
            let mut white = 0;
            let mut contrast = 0;
            for dy in -12..=12 {
                let y = cy + dy as f64;
                let edge = pixel_rgb(frame,scale,(x,y));
                if edge.iter().all(|&v| v >= 240) {
                    white += 1;
                    let inner = pixel_rgb(frame,scale,(x-dir*10.,y));
                    if inner.iter().any(|&v| v < 205) { contrast += 1; }
                }
            }
            white >= 19 && contrast >= 12
        })
    })
}

pub fn workbench_grid_layout(frame: &RgbImage, scale: &CoordScaler, scrolled: bool) -> Option<(usize,usize)> {
    let mut visible = 0;
    for idx in 0..GRID_ROWS*GRID_COLS {
        if workbench_card(frame,scale,idx/GRID_COLS,idx%GRID_COLS)? {
            if visible != idx { return None; } // A hole cannot prove a list end.
            visible += 1;
        }
    }
    let mut overlap = 0;
    if scrolled && visible < GRID_ROWS*GRID_COLS {
        for row in 0..visible/GRID_COLS {
            if workbench_selected_last_column(frame,scale,row) {
                if overlap != 0 { return None; }
                overlap = row + 1;
            }
        }
    }
    Some((visible,overlap))
}

#[cfg(test)]
mod workbench_tail_tests {
    use super::*;
    use image::Rgb;

    #[test]
    fn distinguish_real_bottom_alignment_from_the_lower_edge_alias() {
        let scale=CoordScaler::new(1920,1080);
        for offset in [1.5,24.15] {
            let mut frame=RgbImage::new(1920,1080);
            for col in 0..8 {
                let cx=(179.8+146.4*col as f64) as u32;
                let y=(252.65+offset) as u32;
                for yy in y+50..=y+76 {
                    for x in cx-59..=cx+59 { frame.put_pixel(x,yy,Rgb([233,229,220])); }
                }
            }
            assert_eq!(workbench_grid_offset(&frame,&scale,24.15,1.5),offset);
        }
    }

    #[test]
    fn short_page_keeps_distinct_identical_icons_and_skips_only_selected_overlap() {
        for factor in [1,2] {
            let scale=CoordScaler::new(1920*factor,1080*factor);
            let mut frame=RgbImage::from_pixel(1920*factor,1080*factor,Rgb([95,105,120]));
            for idx in 0..29 {
                let cx=179.8+146.4*(idx%8) as f64;
                let cy=GRID_FIRST_Y+GRID_OFFSET_Y*(idx/8) as f64;
                for dx in [-45.,-20.,0.,20.,45.] {
                    for dy in -22..18 {
                        for x in scale.x(cx+dx)..scale.x(cx+dx+7.) {
                            frame.put_pixel(x as u32,scale.y(cy+dy as f64) as u32,Rgb([230,170,40]));
                        }
                    }
                }
                if idx==2 { assert_eq!(workbench_grid_layout(&frame,&scale,false),Some((3,0))); }
            }
            assert_eq!(workbench_grid_layout(&frame,&scale,true),Some((29,0)));
            for dx in [-65.,65.] {
                for y in 560..620 {
                    frame.put_pixel(scale.x(179.8+146.4*7.+dx) as u32,scale.y(y as f64) as u32,Rgb([255;3]));
                }
            }
            assert_eq!(workbench_grid_layout(&frame,&scale,true),Some((29,3)));
            assert_eq!(workbench_grid_layout(&frame,&scale,false),Some((29,0)));
            // Empty an interior card. No prefix may be published in that case.
            for y in scale.y(220.)..scale.y(270.) {
                for x in scale.x(111.)..scale.x(250.) { frame.put_pixel(x as u32,y as u32,Rgb([95,105,120])); }
            }
            assert_eq!(workbench_grid_layout(&frame,&scale,false),None);
        }
    }
}
