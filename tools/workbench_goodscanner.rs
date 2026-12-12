//! Headless host for the pinned GOODScanner library. No GUI automation or Agent.
use std::sync::{Arc, atomic::{AtomicBool, Ordering}};
use std::path::PathBuf;
use std::time::Duration;

struct FileLogger;
impl log::Log for FileLogger {
    fn enabled(&self, metadata: &log::Metadata) -> bool { metadata.level() <= log::Level::Info || metadata.target().contains("::manager::") }
    fn log(&self, record: &log::Record) {
        if self.enabled(record.metadata()) { eprintln!("{} {}", record.level(), record.args()); }
    }
    fn flush(&self) {}
}
static LOGGER: FileLogger = FileLogger;

fn main() -> anyhow::Result<()> {
    // Initialize before the HTTP diagnostic thread reads window dimensions.
    // Waiting until lazy GameInfo construction returns DPI-virtualized sizes.
    #[cfg(windows)] yas::utils::set_dpi_awareness();
    log::set_logger(&LOGGER).map_err(|_| anyhow::anyhow!("logger initialization failed"))?;
    log::set_max_level(log::LevelFilter::Debug);
    let mut args=std::env::args().skip(1);
    let first=args.next().ok_or_else(||anyhow::anyhow!("port or --replay-selection required"))?;
    if first=="--replay-grid" {
        use genshin_scanner::scanner::common::{backpack_scanner::workbench_grid_layout,coord_scaler::CoordScaler};
        for file in args {
            let frame=image::open(file)?.to_rgb8();
            let scale=CoordScaler::new(frame.width(),frame.height());
            println!("{}",serde_json::to_string(&workbench_grid_layout(&frame,&scale,true))?);
        }
        return Ok(());
    }
    if first=="--replay-equipment-scroll" {
        let jobs:serde_json::Value=serde_json::from_slice(&std::fs::read(args.next().ok_or_else(||anyhow::anyhow!("frame manifest required"))?)?)?;
        for row in jobs.as_array().ok_or_else(||anyhow::anyhow!("array required"))? {
            let filename=row["image"].as_str().ok_or_else(||anyhow::anyhow!("image required"))?;
            let frame=image::open(filename)?.to_rgb8();
            println!("{}",serde_json::json!({"image":filename,"thumb":genshin_scanner::manager::ui_actions::workbench_selection_thumb(&frame)}));
        }
        return Ok(());
    }
    if first=="--replay-corpus" {
        use std::io::{BufRead,Write};
        let input=std::io::BufReader::new(std::fs::File::open(args.next().ok_or_else(||anyhow::anyhow!("JSONL corpus required"))?)?);
        let model=genshin_scanner::scanner::common::ocr_factory::create_ocr_model(&args.next().unwrap_or("ppocrv6tiny".into()))?;
        let mut output=std::io::BufWriter::new(std::io::stdout().lock());
        for (index,line) in input.lines().enumerate(){
            let started=std::time::Instant::now();
            let result=(||->anyhow::Result<serde_json::Value>{
                let job:serde_json::Value=serde_json::from_str(&line?)?;
                let frame=image::open(job["frame"].as_str().ok_or_else(||anyhow::anyhow!("frame required"))?)?.to_rgb8();
                if job["kind"]=="materials"{
                    let n=job["count"].as_u64().filter(|&n|n<=15).ok_or_else(||anyhow::anyhow!("Material count outside 0..15"))? as u32;
                    return Ok(serde_json::json!({"visibleMaterialRarities":genshin_scanner::manager::workbench_enhance::visible_materials(&frame,n)?}));
                }
                if job["kind"]=="material-settings"{
                    return Ok(serde_json::to_value(genshin_scanner::manager::workbench_enhance::observe_material_settings(&frame,model.as_ref())?)?);
                }
                if job["kind"]=="filter"{
                    let (heading,reset,apply)=genshin_scanner::manager::ui_actions::workbench_artifact_filter_labels(&frame,model.as_ref())?;
                    return Ok(serde_json::json!({"verified":heading=="圣遗物筛选" && reset=="重置" && apply=="确认","fields":{"heading":heading,"reset":reset,"apply":apply}}));
                }
                if let Some(request)=job.get("request"){
                    let r=serde_json::from_value(request.clone())?;
                    let observed=genshin_scanner::manager::workbench_enhance::observe_frame(&frame,model.as_ref(),&r)?;
                    let stars=genshin_scanner::manager::workbench_enhance::visible_materials(&frame,observed.material_count)?;
                    return Ok(serde_json::json!({"observation":observed,"visibleMaterialRarities":stars}));
                }
                let regions=job["regions"].as_array().ok_or_else(||anyhow::anyhow!("regions required"))?;
                let mut fields=serde_json::Map::new();
                for region in regions{
                    let [x,y,w,h]:[u32;4]=serde_json::from_value(region["rect"].clone())?;
                    anyhow::ensure!(w>0 && h>0 && x.checked_add(w).is_some_and(|v|v<=frame.width()) && y.checked_add(h).is_some_and(|v|v<=frame.height()),"Region outside frame");
                    let crop=image::imageops::crop_imm(&frame,x,y,w,h).to_image();
                    fields.insert(region["name"].as_str().ok_or_else(||anyhow::anyhow!("region name required"))?.into(),serde_json::json!(model.image_to_text(&crop,false)?));
                }
                Ok(serde_json::json!({"fields":fields}))
            })();
            let row=match result{Ok(v)=>serde_json::json!({"index":index,"result":v,"elapsedMs":started.elapsed().as_millis()}),Err(e)=>serde_json::json!({"index":index,"error":format!("{e:#}"),"elapsedMs":started.elapsed().as_millis()})};
            writeln!(output,"{row}")?;output.flush()?;
        }
        return Ok(());
    }
    if first=="--replay-regions" {
        // Offline diagnostics use the bundled production model and preprocessing.
        // No controller is created and no game input is sent.
        let frame=image::open(args.next().ok_or_else(||anyhow::anyhow!("frame required"))?)?.to_rgb8();
        let regions:Vec<[u32;4]>=serde_json::from_slice(&std::fs::read(args.next().ok_or_else(||anyhow::anyhow!("regions required"))?)?)?;
        let model=genshin_scanner::scanner::common::ocr_factory::create_ocr_model(&args.next().unwrap_or("ppocrv6tiny".into()))?;
        let mut results=Vec::new();
        for [x,y,w,h] in regions {
            anyhow::ensure!(w>0 && h>0 && x.checked_add(w).is_some_and(|v|v<=frame.width()) && y.checked_add(h).is_some_and(|v|v<=frame.height()),"Region outside frame");
            let crop=image::imageops::crop_imm(&frame,x,y,w,h).to_image();
            let doubled=image::imageops::resize(&crop,w*2,h*2,image::imageops::FilterType::CatmullRom);
            results.push(serde_json::json!({"rect":[x,y,w,h],"raw":model.image_to_text(&crop,false)?,"doubled":model.image_to_text(&doubled,false)?}));
        }
        println!("{}",serde_json::to_string(&results)?);
        return Ok(());
    }
    if first=="--replay-enhancement" {
        let frame=image::open(args.next().ok_or_else(||anyhow::anyhow!("frame required"))?)?.to_rgb8();
        let request:genshin_scanner::manager::workbench_enhance::Request=serde_json::from_slice(&std::fs::read(args.next().ok_or_else(||anyhow::anyhow!("request required"))?)?)?;
        let backend=args.next().unwrap_or("ppocrv6tiny".into());
        let model=genshin_scanner::scanner::common::ocr_factory::create_ocr_model(&backend)?;
        let started=std::time::Instant::now();
        let observed=genshin_scanner::manager::workbench_enhance::observe_frame(&frame,model.as_ref(),&request)?;
        let mut result=serde_json::to_value(&observed)?;
        result["observationMs"]=serde_json::json!(started.elapsed().as_millis());
        result["stagePreconditionFailures"]=serde_json::json!(genshin_scanner::manager::workbench_enhance::stage_precondition_failures(&observed));
        result["visibleMaterialRarities"]=serde_json::to_value(genshin_scanner::manager::workbench_enhance::visible_materials(&frame,observed.material_count)?)?;
        println!("{}",result);
        return Ok(());
    }
    if first=="--replay-selection" {
        let frame=image::open(args.next().ok_or_else(||anyhow::anyhow!("frame required"))?)?.to_rgb8();
        let target:genshin_scanner::scanner::common::models::GoodArtifact=serde_json::from_slice(&std::fs::read(args.next().ok_or_else(||anyhow::anyhow!("target required"))?)?)?;
        let backend=args.next().unwrap_or("ppocrv4".into());
        let model=genshin_scanner::scanner::common::ocr_factory::create_ocr_model(&backend)?;
        let mappings=genshin_scanner::scanner::common::mappings::MappingManager::new(&Default::default())?;
        println!("{}",genshin_scanner::manager::ui_actions::workbench_replay_selection(&frame,&target,model.as_ref(),&mappings)?);
        return Ok(());
    }
    let port:u16=first.parse()?;
    let config_path=PathBuf::from(args.next().ok_or_else(|| anyhow::anyhow!("config required"))?);
    let shutdown_file=PathBuf::from(args.next().ok_or_else(|| anyhow::anyhow!("shutdown marker required"))?);
    anyhow::ensure!(args.next().is_none(), "unexpected arguments");
    anyhow::ensure!(std::env::var("WORKBENCH_GOOD_TOKEN").is_ok(), "local authorization missing");
    anyhow::ensure!(std::env::var_os("ORT_DYLIB_PATH").is_some(), "bundled ONNX runtime required");
    let mut config: genshin_scanner::cli::GoodUserConfig=serde_json::from_slice(&std::fs::read(config_path)?)?;
    config.lang="zh".into();config.save_on_cancel=false;
    yas::lang::set_lang("zh");
    let enabled=Arc::new(AtomicBool::new(true));let shutdown=Arc::new(AtomicBool::new(false));
    let flag=shutdown.clone();
    std::thread::spawn(move || {
        while !flag.load(Ordering::Relaxed) {
            if shutdown_file.exists() || std::env::var_os("WORKBENCH_STOP_FILE").map(|p|PathBuf::from(p).exists()).unwrap_or(false) {flag.store(true,Ordering::Relaxed);break;}
            std::thread::sleep(Duration::from_millis(50));
        }
    });
    std::thread::Builder::new().name("goodscanner-executor".into()).stack_size(32*1024*1024)
        .spawn(move || genshin_scanner::cli::run_server_core(&config,port,&Default::default(),enabled,shutdown,
                                                          true,true,false,false,None))?
        .join().map_err(|_|anyhow::anyhow!("GOODScanner executor panicked"))?
}
