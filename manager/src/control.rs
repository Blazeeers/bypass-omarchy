use super::*;
use std::os::unix::fs::OpenOptionsExt;
use std::path::PathBuf;

fn token() -> Result<String> {
    fs::read_to_string("/proc/sys/kernel/random/uuid").map(|x| x.trim().to_owned()).map_err(|_| "Нет ID")
}

fn patch(v: Value, rev: u64) -> Result<Value> {
    let file = PathBuf::from(env::var_os("BYPASS_DATA_DIR").ok_or("Нет каталога")?).join(token()?);
    let mut out = fs::OpenOptions::new().create_new(true).write(true).mode(0o600).open(&file).map_err(|_| "Нет доступа к профилю")?;
    let result = serde_json::to_writer(&mut out,&v).map_err(|_| "Ошибка записи")
        .and_then(|_| call("set",Some(rev),&["-patch-file".into(),file.to_string_lossy().into_owned()]));
    let _ = fs::remove_file(file);
    result
}

fn revision(v: &Value) -> Result<u64> {
    v["config_rev"].as_u64().ok_or("Нет ревизии")
}

// Versions through 0.1.0 stored split routing even for explicit SOCKS5.
// Use the revision displayed by the catalog and never start on a failed change.
pub fn prepare_session(rev: u64) -> Result<u64> {
    let read = || call("settings", None, &["-keys".into(), "capture_mode,routing_mode".into()]);
    let settings = read()?;
    if revision(&settings)? != rev {
        return Err("Настройки изменились. Обновите список серверов");
    }
    let config = &settings["settings"];
    match config["capture_mode"].as_str() {
        Some("tun_split" | "tun_full") => return Ok(rev),
        Some("existing_proxy") if config["routing_mode"] == "all" => return Ok(rev),
        Some("existing_proxy") => {}
        _ => return Err("Не удалось определить режим захвата"),
    }
    let changed = patch(json!({"routing_mode":"all"}), rev)?;
    let current = read()?;
    if revision(&current)? != revision(&changed)?
        || current["settings"]["capture_mode"] != "existing_proxy"
        || current["settings"]["routing_mode"] != "all"
    {
        return Err("Маршрут SOCKS5 не подтверждён. Запуск отменён");
    }
    revision(&current)
}

pub fn configure(args: &[String]) -> Result<Value> {
    let settings = call("settings",None,&["-keys".into(),"routing_profiles,routing_active,automation,capture_mode,routing_mode".into()])?;
    let rev = revision(&settings)?;
    let mut profiles = settings["settings"]["routing_profiles"].clone();
    if profiles.is_null() { profiles = json!({}); }
    let map = profiles.as_object_mut().ok_or("Некорректные профили")?;
    match args {
        [key,value] if key=="capture" && ["existing_proxy","tun_split","tun_full"].contains(&value.as_str())=>{
            if call("status",None,&[])?["health"]["session"]["state"]!="stopped"{return Err("Остановите сеанс перед сменой захвата");}
            let mode=if value=="tun_split"{"blocked"}else{"all"};
            patch(json!({"capture_mode":value,"routing_mode":mode}),rev)
        }
        [mode] if ["manual","profile","automatic"].contains(&mode.as_str()) =>
            patch(json!({"automation":{"version":1,"preset":mode}}),rev),
        [key] if key.is_empty() || map.contains_key(key) => patch(json!({"routing_active":key}),rev),
        [name, domain, path] => {
            if !["vpn","auto","direct","zapret","tgws"].contains(&path.as_str())
                || name.is_empty() || name.len()>64 || !name.bytes().all(|c| c.is_ascii_alphanumeric() || b"_-".contains(&c))
                || map.contains_key(name) || ["manual","profile","automatic"].contains(&name.as_str()) {
                return Err("Нужно новое имя латиницей без пробелов");
            }
            let domains:Vec<_> = domain.split(',').map(str::trim).collect();
            if domains.iter().any(|s| s.is_empty() || !s.bytes().all(|b| b.is_ascii_alphanumeric() || b".-".contains(&b))) {
                return Err("Укажите домены через запятую, без https://");
            }
            map.insert(name.clone(),json!({"name":name,"rules":[{"domains":domains,"path":path}]}));
            patch(json!({"routing_profiles":profiles,"routing_active":name}),rev)
        }
        _=> Err("Профиль не найден"),
    }
}

pub fn query(action:&str,args:&[String])->Result<Value>{
    let mut cmd = Command::new("bypass-ctl");
    match action {
        "modules"|"enable"|"disable"|"runtime-start"|"runtime-stop"|"runtime-restart" => {
            cmd.args(["modules",if action=="modules" {"runtime-status"} else {action}]);
        }
        "history"=>{cmd.args(["quality","history"]);}
        "flows"=>{cmd.args(["connections","list"]);}
        "rules"=>{
            let s=call("settings",None,&["-keys".into(),"routing_profiles,routing_active,automation,capture_mode,routing_mode".into()])?;
            let names:Vec<_>=s["settings"]["routing_profiles"].as_object().into_iter().flat_map(|m|m.keys()).collect();
            return Ok(json!({"routing":s["settings"]["routing_mode"],"capture":s["settings"]["capture_mode"],"names":names,"active":s["settings"]["routing_active"],"mode":s["automation"]["preset"]}));
        }
        _=>return Err("Нет команды")
    }
    cmd.arg("-data-dir").arg(env::var_os("BYPASS_DATA_DIR").ok_or("Нет каталога")?);
    if action.starts_with("runtime-") || matches!(action,"enable"|"disable") {
        let id=args.first().filter(|id| !id.is_empty() && !id.starts_with('-')).ok_or("Нет модуля")?;
        cmd.arg(id);
    }
    let output=cmd.output().map_err(|_|"Нет bypass-ctl")?;
    if !output.status.success(){return Err("Ядро не выполнило команду");}
    if action.starts_with("runtime-") || matches!(action,"enable"|"disable"){return query("modules",&[]);}
    let data:Value=serde_json::from_slice(&output.stdout).map_err(|_|"Нет ответа")?;
    let (field,keys):(&str,&[&str])=match action{
        "history"=>("samples",&["node","window_start_ms","rx_bps","tx_bps"]),
        "flows"=>("connections",&["target","upstream","rx_bytes","tx_bytes","protocol"]),
        _=>("modules",&["module_id","id","state","status","running","observed","enabled","installed","autostart","version","readiness"]),
    };
    let rows=data[field].as_array().or_else(||data["items"].as_array()).or_else(||data.as_array()).ok_or("Нет списка от ядра")?;
    let mut items:Vec<_>=rows.iter().take(100).map(|row|{
        let mut item=json!({});
        for &key in keys {
            if !row[key].is_object() && !row[key].is_array(){item[key]=row[key].clone();}
        }
        item
    }).collect();
    if action=="modules" {
        for row in &mut items {
            let Some(id)=row["module_id"].as_str().or_else(||row["id"].as_str()) else {continue;};
            if !matches!(id,"zapret2"|"tg-ws-proxy"){continue;}
            if let Ok(v)=module_command("profiles-list",id,&[]){
                let profiles:Vec<_>=v["profiles"].as_array().into_iter().flatten()
                    .filter_map(|p|p["profile_id"].as_str().or_else(||p["id"].as_str()).or_else(||p.as_str())).collect();
                row["profiles"]=json!(profiles);
            }
        }
    }
    Ok(json!({"items":items}))
}

pub fn import(args:&[String],input:&str,refresh:bool)->Result<Value>{
    use std::process::Stdio;
    let components=PathBuf::from(env::var_os("BYPASS_COMPONENTS").ok_or("Нет каталога компонентов")?);
    let probe=args.get(1).filter(|s|s.starts_with("https://") && !s.contains('@')).ok_or("Нужен HTTPS-адрес проверки")?;
    let before=call("nodes",None,&[])?;
    let rev=revision(&before)?;
    let n=before["catalog_rev"].as_u64().and_then(|x|x.checked_add(1)).ok_or("Нет ревизии каталога")?;
    let dir=components.join(format!("import-{}",token()?));
    let mut cmd=Command::new("bypass-import");
    match args.first().map(String::as_str) {
        Some("links")=>{},
        Some("subscription")=>{cmd.arg("-fetch");},
        _=>return Err("Неверный источник")
    }
    let mut child=cmd.arg("-out").arg(&dir).arg("-rev").arg(n.to_string()).arg("-probe").arg(probe)
        .stdin(if input.is_empty(){Stdio::inherit()}else{Stdio::piped()})
        .stdout(Stdio::null()).stderr(Stdio::null()).spawn().map_err(|_|"Не найден bypass-import")?;
    if let Some(mut pipe)=child.stdin.take(){
        use std::io::Write;
        if pipe.write_all(input.as_bytes()).is_err(){let _=child.wait();return Err("Ошибка передачи подписки");}
    }
    let out=child.wait_with_output().map_err(|_|"Импорт прерван")?;
    if !out.status.success(){return Err("Проверьте ссылки и адрес проверки");}
    if call("status",None,&[])?["health"]["session"]["state"]!="stopped" {
        return Err("Сначала остановите сеанс");
    }
    let target=components.join("nodes.json");
    let marker=components.join(".import-pending");
    // IDs only identify host and port. Never forward a local probe URL
    // through a different outbound, even if its ID was reused.
    let candidate_path = dir.join("nodes.json");
    if !marker.exists() && target.is_file() {
        let old: Value = serde_json::from_slice(&fs::read(&target).map_err(|_|"Нет доступа к узлам")?)
            .map_err(|_|"Повреждён исходный каталог")?;
        let mut next: Value = serde_json::from_slice(&fs::read(&candidate_path).map_err(|_|"Нет новых узлов")?)
            .map_err(|_|"Некорректные узлы")?;
        if retain_probes(&old, &mut next) {
            fs::write(&candidate_path, next.to_string()).map_err(|_|"Не удалось сохранить проверки")?;
        }
    }
    if refresh && !marker.exists() {
        let new_bytes=fs::read(dir.join("nodes.json")).map_err(|_|"Нет новых узлов")?;
        let updated:Value=serde_json::from_slice(&new_bytes).map_err(|_|"Некорректные узлы")?;
        if let Some(active)=before["active_node"].as_str(){
            if updated.get(active).is_none(){let _=fs::remove_dir_all(&dir);return Err("Выбранный сервер исчез. Требуется ручной импорт");}
        }
        if fs::read(&target).ok().and_then(|b|serde_json::from_slice::<Value>(&b).ok()).as_ref()==Some(&updated){
            let _=fs::remove_dir_all(&dir);
            return Ok(json!({"count":updated.as_object().map(|m|m.len()),"unchanged":true}));
        }
    }
    let backup=dir.join("previous.json");
    if target.try_exists().map_err(|_|"Нет доступа к узлам")? {
        fs::hard_link(&target,&backup).map_err(|_|"Не удалось сохранить предыдущие узлы")?;
    }
    let prior=marker.exists();
    if !prior {
        let file=fs::OpenOptions::new().create_new(true).write(true).mode(0o600).open(&marker).map_err(|_|"Не удалось подготовить импорт")?;
        file.sync_all().map_err(|_|"Не удалось подготовить импорт")?;
    }
    let submitted=match call("catalog",Some(rev),&["-source".into(),dir.join("catalog.json").to_string_lossy().into_owned()]){
        Ok(s)=>s,
        Err(e)=>{
            if !prior && e=="Ядро отклонило запрос"{let _=fs::remove_file(&marker);}
            return Err(e);
        }
    };
    let job=submitted["job_id"].as_str().ok_or("Не получен ID задания")?;
    for _ in 0..50 {
        let v=call("job",None,&["-job-id".into(),job.to_string()])?;
        if matches!(v["state"].as_str(),Some("failed"|"cancelled"|"canceled")){if !prior{let _=fs::remove_file(&marker);}return Err("Ядро отклонило каталог");}
        let current=call("nodes",None,&[])?;
        if current["catalog_rev"]==n {
            let candidate:Value=serde_json::from_slice(&fs::read(dir.join("catalog.json")).map_err(|_|"Ошибка чтения")?).map_err(|_|"Ошибка каталога")?;
            let ids=|x:&Value|->Vec<String>{x["nodes"].as_array().into_iter().flatten().filter_map(|row|row["id"].as_str().map(str::to_owned)).collect()};
            let mut actual=ids(&current);
            let mut expected=ids(&candidate);
            actual.sort();expected.sort();
            if actual.is_empty() || actual!=expected {return Err("Каталог изменён другим клиентом");}
            fs::rename(dir.join("nodes.json"),target).map_err(|_|"Каталог обновлён, требуется восстановить nodes.json из import-*")?;
            fs::remove_file(&marker).map_err(|_|"Не удалось подтвердить запись узлов")?;
            return Ok(json!({"count":actual.len()}));
        }
        std::thread::sleep(std::time::Duration::from_millis(200));
    }
    Err("Результат импорта неизвестен. Проверьте каталог перед запуском")
}

pub fn package(action:&str,args:&[String])->Result<Value>{
    let [id,source]=args else{return Err("Укажите модуль и источник");};
    if !["zapret2","tg-ws-proxy"].contains(&id.as_str()){return Err("Неизвестный модуль");}
    let operation=if action=="module-install"{
        let path=PathBuf::from(source);
        if !path.is_absolute() || !path.is_dir(){return Err("Нужен абсолютный путь к каталогу пакета");}
        "apply"
    }else{
        if source.is_empty() || source.starts_with('-'){return Err("Нет ID транзакции");}
        "rollback"
    };
    let output=Command::new("bypass-ctl").args(["modules",operation,"-data-dir"])
        .arg(env::var_os("BYPASS_DATA_DIR").ok_or("Нет профиля")?).arg(id).arg(source).arg(token()?)
        .output().map_err(|_|"Нет bypass-ctl")?;
    if !output.status.success(){return Err("Ядро отказало. Проверьте пакет, подпись и журнал");}
    let result:Value=serde_json::from_slice(&output.stdout).map_err(|_|"Сверьте состояние модуля")?;
    let mut view=query("modules",&[])?;
    view["transaction"]=result["transaction_id"].clone();
    Ok(view)
}

fn module_command(sub:&str,id:&str,extra:&[String])->Result<Value>{
    let out=Command::new("bypass-ctl").args(["modules",sub,"-data-dir"])
        .arg(env::var_os("BYPASS_DATA_DIR").ok_or("Нет профиля")?)
        .arg(id).args(extra).output().map_err(|_|"Нет bypass-ctl")?;
    if !out.status.success(){return Err("Проверьте установку модуля и доступность профиля");}
    serde_json::from_slice(&out.stdout).map_err(|_|"Некорректный ответ модуля")
}

pub fn module_options(action:&str,args:&[String])->Result<Value>{
    let id=args.first().filter(|s|matches!(s.as_str(),"zapret2"|"tg-ws-proxy")).ok_or("Нет модуля")?;
    let fields=&args[1..];
    match (action,fields){
        ("module-profile",[key]) if !key.is_empty() && !key.starts_with('-')=>{
            let check=module_command("profiles-validate",id,fields)?;
            if check["valid"]==false{return Err("Несовместимый профиль");}
            module_command("profiles-select",id,fields)?;
        }
        ("module-autostart",[policy]) if matches!(policy.as_str(),"on"|"off")=>{
            module_command("settings-update",id,&[json!({"launch_policy":policy}).to_string()])?;
        }
        ("module-port",[port]) if id=="tg-ws-proxy"=>{
            let port=port.parse::<u16>().ok().filter(|p|*p!=0).ok_or("Нужен порт 1–65535")?;
            module_command("settings-update",id,&[json!({"port":port}).to_string()])?;
        }
        _=>return Err("Недопустимая настройка модуля"),
    }
    query("modules",&[])
}

fn retain_probes(old: &Value, next: &mut Value) -> bool {
    let Some(nodes) = next.as_object_mut() else { return false };
    let mut changed = false;
    for (id, node) in nodes {
        let Some(previous) = old.get(id) else { continue };
        if ["engine", "outbound", "probe"].iter().any(|key| node[*key] != previous[*key]) {
            continue;
        }
        for key in ["data_probe", "probe2"] {
            if node.get(key).is_none() && previous[key].is_string() {
                node[key] = previous[key].clone();
                changed = true;
            }
        }
    }
    changed
}

#[test]
fn retains_probes_only_for_unchanged_nodes() {
    let old = json!({"a":{"engine":"xray","outbound":{"port":1},"probe":"p","data_probe":"d"}});
    let mut next = json!({"a":{"engine":"xray","outbound":{"port":2},"probe":"p"}});
    assert!(!retain_probes(&old, &mut next));
    next["a"]["outbound"]["port"] = json!(1);
    assert!(retain_probes(&old, &mut next));
    assert_eq!(next["a"]["data_probe"], "d");
    assert!(!retain_probes(&old, &mut next));
}
