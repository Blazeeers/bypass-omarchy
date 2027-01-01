mod subscription;
mod control;
use serde_json::{json, Value};
use std::{env, fs, process::Command};

type Result<T> = std::result::Result<T, &'static str>;

fn call(action: &str, rev: Option<u64>, extra: &[String]) -> Result<Value> {
    let dir = env::var_os("BYPASS_DATA_DIR").ok_or("Не задан BYPASS_DATA_DIR")?;
    let mut ctl = Command::new("bypass-ctl");
    ctl.arg(action).arg("-data-dir").arg(dir);
    if let Some(n) = rev {
        let id = fs::read_to_string("/proc/sys/kernel/random/uuid")
            .map_err(|_| "Нет идентификатора операции")?;
        ctl.arg("-expected-rev").arg(n.to_string()).arg("-operation-id").arg(id.trim());
    }
    let out = ctl.args(extra).output().map_err(|_| "Не удалось запустить bypass-ctl")?;
    match out.status.code() {
        Some(0) => serde_json::from_slice(&out.stdout).map_err(|_| "Некорректный ответ"),
        Some(1) => Err("Ядро недоступно"),
        Some(3) => Err("Версии API несовместимы"),
        Some(5) => Err("Ядро отклонило запрос"),
        _ => Err("Результат неизвестен. Проверьте состояние"),
    }
}

fn snapshot(v: &Value) -> Result<Value> {
    let h = &v["health"];
    let r = &h["readiness"];
    let state = h["session"]["state"].as_str().ok_or("Нет состояния сеанса")?;
    let executor = &h["executor"];
    let ready = h["status"] == "ok" && r["session"] == true
        && r["http_path"] != false && executor["path_stale"] != true;
    let level = match state {
        "running" if ready => "ok",
        "stopped" if h["status"] == "ok" => "off",
        _ => "degraded",
    };
    Ok(json!({"level":level,"graph":h["graph"],
        "listen":executor["listen"].as_str(),"engine":executor["engine"].as_str(),
        "tun":executor["tun"].as_bool(),"protocol":executor["protocol"].as_str(),
        "path":executor["path"].as_str(),"state":state,"storage":r["storage"].as_bool(),
        "worker":r["worker"].as_bool(),"config":r["config"].as_bool(),
        "session":r["session"].as_bool()}))
}

fn server_caption(node: &Value) -> Option<String> {
    let outbound = &node["outbound"];
    let protocol = outbound["protocol"].as_str()?;
    if !["socks","vmess","vless","trojan","shadowsocks","http"].contains(&protocol) { return None; }
    let settings = &outbound["settings"];
    let server = settings["vnext"].get(0).or_else(||settings["servers"].get(0)).unwrap_or(settings);
    let host = server["address"].as_str()?;
    let port = server["port"].as_u64()?;
    if host.len()>253 || !host.bytes().all(|b| b.is_ascii_alphanumeric() || b".-:[]".contains(&b)) {return None;}
    Some(format!("{}   ·   {}:{}",protocol.to_uppercase(),host,port))
}

fn catalog(action: &str) -> Result<Value> {
    let data = call(action, None, &[])?;
    let (key, active, pending) = if action == "nodes" {
        ("node_id", "active_node", "pending_node")
    } else {
        ("profile_id", "active_profile", "pending_profile")
    };
    let rows = data[action].as_array().ok_or("Формат каталога неизвестен")?;
    let private = if action=="nodes" {
        env::var_os("BYPASS_COMPONENTS").and_then(|dir|fs::read(std::path::PathBuf::from(dir).join("nodes.json")).ok())
            .and_then(|b|serde_json::from_slice::<Value>(&b).ok())
    } else {None};
    let items: Vec<_> = rows.iter().filter_map(|row| {
        let id = row[key].as_str().or_else(|| row["id"].as_str())?;
        let name = row["name"].as_str().or_else(|| row["label"].as_str()).unwrap_or(id);
        let caption = if name==id {private.as_ref().and_then(|m|server_caption(&m[id]))}else{None};
        Some(json!({"id":id, "name":caption.as_deref().unwrap_or(name), "active":data[active] == id,
            "pending":data[pending] == id}))
    }).collect();
    if rows.len() != items.len() {
        return Err("Неполные данные каталога");
    }
    Ok(json!({"items":items,"rev":data["config_rev"].as_u64().map(|n| n.to_string()),
        "catalog":data["catalog_rev"].as_u64().map(|n| n.to_string())}))
}

fn run(action: &str) -> Result<Value> {
    let mut message = None;
    match action {
        "status" | "details" => {}
        "start" | "stop" | "restart" => {
            let lock=env::var_os("BYPASS_COMPONENTS").map(fs::File::open).transpose().map_err(|_|"Нет каталога компонентов")?;
            if let Some(file)=lock.as_ref(){file.try_lock().map_err(|_|"Дождитесь завершения импорта")?;}
            if action!="stop" && env::var_os("BYPASS_COMPONENTS").is_some_and(|d|std::path::PathBuf::from(d).join(".import-pending").exists()){
                return Err("Импорт был прерван. Повторите импорт перед запуском");
            }
            let (before, after) = if action == "start" {
                ("stopped", "running")
            } else if action == "restart" { ("running","running") } else {
                ("running", "stopped")
            };
            let nodes = call("nodes", None, &[])?;
            let rev = nodes["config_rev"].as_u64().ok_or("Нет ревизии настроек")?;
            let mut current=snapshot(&call("status", None, &[])?)?;
            if current["state"] != before && !(action=="stop" && current["state"]=="degraded") {
                return Err("Состояние изменилось");
            }
            let rev = if action == "stop" {
                rev
            } else {
                let selected = nodes["pending_node"].as_str().filter(|s| !s.is_empty())
                    .or_else(|| nodes["active_node"].as_str().filter(|s| !s.is_empty()));
                if selected.is_none() {
                    current["error"] = json!(if nodes["nodes"].as_array().is_some_and(Vec::is_empty) {
                        "Нет серверов. Добавьте их на вкладке «Импорт»"
                    } else {
                        "Не выбран сервер. Выберите узел на вкладке «Серверы»"
                    });
                    return Ok(current);
                }
                control::prepare_session(rev)?
            };
            let result = call(action, Some(rev), &[]);
            let mut view = snapshot(&call("status", None, &[])?)?;
            if let Err(error) = result {
                view["error"] = json!(error);
            } else if view["state"] != after {
                view["error"] = json!("Изменение пока не подтверждено");
            }
            return Ok(view);
        }
        "apply" | "select" => {
            let mut args = env::args().skip(2);
            let id = args.next().filter(|s| !s.is_empty()).ok_or("Нет ID")?;
            let rev = args.next().and_then(|s| s.parse::<u64>().ok()).ok_or("Нет ревизии")?;
            let extra = if action == "select" {
                let n = args.next().and_then(|s| s.parse::<u64>().ok()).ok_or("Нет каталога")?;
                vec!["-node-id".into(), id, "-catalog-rev".into(), n.to_string(), "-mode".into(), "manual".into()]
            } else {
                vec!["-profile-id".into(), id]
            };
            message = match call(action, Some(rev), &extra) {
                Err(e) => Some(e),
                Ok(v) if v["deferred"] == true => Some("Выбор отложен до нового сеанса"),
                _ => None,
            };
        }
        _ => return Err("Неизвестное действие"),
    }
    let mut view = snapshot(&call("status", None, &[])?)?;
    if action != "status" {
        view["subscription"]=subscription::info();
        view["tunAvailable"]=json!(env::var_os("BYPASS_DATA_DIR").map(std::path::PathBuf::from).is_some_and(|p|p.join("../tun-service").is_file()) && std::path::Path::new("/dev/net/tun").exists());
        for name in ["profiles", "nodes"] {
            view[name] = catalog(name).unwrap_or_else(|e| json!({"error":e}));
        }
    }
    view["error"] = json!(message);
    Ok(view)
}

fn main() {
    let action = env::args().nth(1).unwrap_or_else(|| "status".into());
    let args:Vec<_>=env::args().skip(2).collect();
    let view = match action.as_str() {
        "import"|"refresh"|"tick"|"forget"|"schedule"=>subscription::run(&action,&args),
        "module-port"|"module-profile"|"module-autostart"=>control::module_options(&action,&args),
        "module-install"|"module-rollback"=>control::package(&action,&args),
        "configure"=>control::configure(&args).and_then(|_|control::query("rules",&[])),
        "rules"|"modules"|"runtime-start"|"runtime-stop"|"runtime-restart"|"enable"|"disable"|"flows"|"history"=>control::query(&action,&args),
        _=>run(&action)
    }.unwrap_or_else(|e| json!({"level":"unknown","error":e}));
    println!("{}", view);
}

#[test]
fn readiness_is_not_connectivity() {
    let mut v = json!({"health":{"status":"ok","session":{"state":"stopped"},
        "readiness":{"session":true},"secret":"private"}});
    assert_eq!(snapshot(&v).unwrap()["level"], "off");
    v["health"]["session"]["state"] = json!("running");
    assert_eq!(snapshot(&v).unwrap()["level"], "ok");
    v["health"]["readiness"]["session"] = json!(false);
    assert_eq!(snapshot(&v).unwrap()["level"], "degraded");
    assert!(!snapshot(&v).unwrap().to_string().contains("private"));
    assert!(snapshot(&Value::Null).is_err());
    assert!(run("restart").is_err());
}


#[test]
fn caption_omits_private_fields(){
    let v=json!({"outbound":{"protocol":"vless","settings":{"vnext":[{"address":"vpn.example","port":443,"users":[{"id":"secret"}]}]}}});
    assert_eq!(server_caption(&v).unwrap(),"VLESS   ·   vpn.example:443");
}
