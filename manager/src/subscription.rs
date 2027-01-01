use super::*;
use std::io::{Read,Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

fn file() -> Result<PathBuf> {
    Ok(PathBuf::from(env::var_os("BYPASS_DATA_DIR").ok_or("Нет профиля")?).join("omarchy-subscription.json"))
}
fn now()->u64{ SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs() }
fn read()->Result<Value>{
    let bytes=fs::read(file()?).map_err(|_|"Подписка не сохранена")?;
    serde_json::from_slice(&bytes).map_err(|_|"Не удалось прочитать настройки подписки")
}
fn save(v:&Value)->Result<()>{
    let target=file()?;
    let tmp=target.with_extension("new");
    let mut f=fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(&tmp).map_err(|_|"Не удалось открыть настройки подписки")?;
    let result=(||{
        f.write_all(v.to_string().as_bytes())?;
        f.sync_all()?;
        fs::rename(&tmp,&target)
    })();
    if result.is_err(){let _=fs::remove_file(tmp);}
    result.map_err(|_|"Не удалось сохранить подписку")
}
pub fn info()->Value{
    match read(){
        Ok(v)=>json!({"saved":true,"updated":v["updated"],"hours":v["hours"],"failed":v["failed"]}),
        Err(_)=>json!({"saved":false}),
    }
}
pub fn run(action:&str,args:&[String])->Result<Value>{
    let dir=PathBuf::from(env::var_os("BYPASS_COMPONENTS").ok_or("Нет компонентов")?);
    let lock=fs::File::open(&dir).map_err(|_|"Нет компонентов")?;
    lock.try_lock().map_err(|_|"Идёт изменение сеанса или каталога")?;
    let mut settings=match action{
        "forget"=>{if file()?.exists(){fs::remove_file(file()?).map_err(|_|"Не удалось удалить подписку")?;}return Ok(info());}
        "import"=>Value::Null,
        "tick" if !file()?.exists()=>return Ok(info()),
        _=>read()?,
    };
    if action=="schedule"{
        let hours=args.first().and_then(|s|s.parse::<u64>().ok()).filter(|n|[0,6,12,24,48].contains(n)).ok_or("Некорректный интервал")?;
        settings["hours"]=json!(hours);
        save(&settings)?;
        return Ok(info());
    }
    if action=="tick"{
        let hours=settings["hours"].as_u64().unwrap_or(0);
        if ![6,12,24,48].contains(&hours) || now().saturating_sub(settings["updated"].as_u64().unwrap_or(0)) < hours*3600{return Ok(info());}
    }
    if call("status",None,&[])?["health"]["session"]["state"]!="stopped" {
        if action=="tick"{return Ok(info());}
        return Err("Сначала остановите сеанс");
    }
    let mut input=String::new();
    let mut request=args.to_vec();
    if action=="import"{
        if args.first().map(String::as_str)==Some("subscription"){
            std::io::stdin().take(16385).read_to_string(&mut input).map_err(|_|"Не удалось прочитать подписку")?;
            let url=input.trim();
            if !url.starts_with("https://") || input.len()>16384 || url.contains(char::is_whitespace){return Err("Проверьте HTTPS-ссылку");}
            if args.get(2).map(String::as_str)==Some("remember"){
                settings=json!({"url":url,"probe":args.get(1),"hours":24});
            }
        }
    } else {
        input=settings["url"].as_str().ok_or("Нет ссылки")?.to_owned();
        request=vec!["subscription".into(),settings["probe"].as_str().ok_or("Нет проверки")?.to_owned()];
    }
    let result=control::import(&request,input.trim(),action!="import");
    if !settings.is_null() && (result.is_ok() || action!="import"){
        settings["failed"]=json!(result.is_err());
        if result.is_ok(){settings["updated"]=json!(now());}
        save(&settings)?;
    } else if result.is_ok() && file()?.exists(){
        fs::remove_file(file()?).map_err(|_|"Отключите прежнюю подписку")?;
    }
    let mut out=result?;
    out["subscription"]=info();
    Ok(out)
}
