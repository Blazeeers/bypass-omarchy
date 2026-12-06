"""Секреты (Ф5): ссылки, UUID и ключи не выходят наружу в открытом виде."""

from __future__ import annotations

import base64
import json

from omavpn_core import secrets

UUID = "123e4567-e89b-12d3-a456-426614174000"
PBK = "PUBLICKEY_abcdef123456"
VLESS = (
    f"vless://{UUID}@de.example.com:443"
    f"?encryption=none&security=reality&pbk={PBK}&sid=ab12cd#Германия"
)


def test_redact_link_keeps_scheme_host_and_name():
    out = secrets.redact_link(VLESS)
    assert out.startswith("vless://")
    assert UUID not in out
    assert PBK not in out
    assert "de.example.com:443" in out
    assert "#Германия" in out
    assert "pbk=…" in out


def test_redact_text_removes_link_body_and_bare_uuid():
    text = f"Сервер: {VLESS} | id: {UUID}"
    out = secrets.redact_text(text)
    assert UUID not in out
    assert PBK not in out
    assert "de.example.com" in out
    # Повторная маскировка не портит уже замаскированное.
    assert secrets.redact_text(out) == out


def test_redact_obj_nested_dict_and_list():
    obj = {
        "subscription_url": "https://sub.example.com/token-abc",
        "servers": [
            {"id": "zapret", "publicKey": PBK, "address": "de.example.com", "port": 443},
            {"id": "vpn", "uuid": UUID},
        ],
        "note": "обычный текст",
        "enabled": True,
        "count": 3,
    }

    out = secrets.redact_obj(obj)

    assert out["subscription_url"] == secrets.MASK
    assert out["note"] == "обычный текст"
    assert out["enabled"] is True and out["count"] == 3
    assert out["servers"][0]["id"] == "zapret"  # короткое имя — не секрет
    assert out["servers"][0]["publicKey"] == secrets.MASK
    assert out["servers"][1]["uuid"] == secrets.MASK
    assert isinstance(out["servers"], list)
    # Исходный объект не испорчен.
    assert obj["servers"][0]["publicKey"] == PBK


def test_redact_obj_masks_vless_inside_string():
    out = secrets.redact_obj({"raw": f"строка {VLESS} конец"})
    assert UUID not in json.dumps(out, ensure_ascii=False)
    assert PBK not in json.dumps(out, ensure_ascii=False)


def test_redact_ss_and_vmess():
    ss_body = base64.b64encode(b"aes-256-gcm:supersecretpassword").decode()
    ss_link = f"ss://{ss_body}@ss.example.com:8388#Дом"
    ss_out = secrets.redact_link(ss_link)
    assert ss_out.startswith("ss://")
    assert "supersecretpassword" not in ss_out
    assert "ss.example.com:8388" in ss_out

    vmess_body = base64.b64encode(
        json.dumps({"add": "vm.example.com", "port": "443", "id": UUID, "ps": "Имя"}).encode()
    ).decode()
    vmess_out = secrets.redact_link(f"vmess://{vmess_body}")
    assert vmess_out.startswith("vmess://")
    assert UUID not in vmess_out
    assert "vm.example.com:443" in vmess_out
    assert "Имя" in vmess_out


def test_redact_text_leaves_plain_text_and_none():
    assert secrets.redact_text("omnivore.app/direct") == "omnivore.app/direct"
    assert secrets.redact_text("") == ""
    assert secrets.redact_text(None) is None
