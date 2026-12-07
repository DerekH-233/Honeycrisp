"""决定这次用哪种解密方式（wrapper-manager / 经典 wrapper / 都没有）。"""
from __future__ import annotations

from amdl.engine.wrapper import WrapperConfig, probe as probe_classic
from amdl.engine.wrapper_http import WrapperHttp


def resolve(cfg: dict) -> dict:
    """{kind: manager|classic|None, manager: {...}, classic: {...}, region}"""
    mode = cfg.get("decrypt_backend") or "auto"
    manager: dict = {"online": False, "ready": False, "manager": False, "regions": [], "accounts": 0, "error": "未启用"}
    classic: dict = {"decrypt": False, "m3u8": False, "host": cfg.get("wrapper_host"),
               "decrypt_port": cfg.get("wrapper_decrypt_port"), "m3u8_port": cfg.get("wrapper_m3u8_port")}
    if mode in ("auto", "manager"):
        manager = WrapperHttp(cfg.get("manager_url") or "127.0.0.1:8080").probe()
    if mode in ("auto", "classic") and not (mode == "auto" and manager["ready"]):
        classic = probe_classic(WrapperConfig.from_config(cfg))
    kind = None
    if manager["online"] and manager["ready"]:
        kind = "manager"
    elif classic["decrypt"]:
        kind = "classic"
    region = ""
    for r in manager.get("regions") or []:
        r = str(r).strip().lower()
        if len(r) == 2 and r.isalpha():
            region = r
            break
    return {"kind": kind, "mode": mode, "manager": manager, "classic": classic, "region": region,
            "manager_url": cfg.get("manager_url") or "127.0.0.1:8080"}


def manager_client(cfg: dict) -> WrapperHttp:
    return WrapperHttp(cfg.get("manager_url") or "127.0.0.1:8080")
