"""Saved settings: several site profiles (url, username, password) and named station groups.

Kept in %APPDATA%\\tidypptsdd\\config.json. A password is only saved when the user asks,
encrypted with Windows DPAPI for the current Windows user.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .downloader import (
    Settings,
    config_path,
    decrypt_password,
    encrypt_password,
    parse_locations,
    password_store_available,
)


@dataclass
class Profile:
    name: str
    url: str = ""
    username: str = ""
    password_blob: str = field(default="", repr=False)

    @property
    def remembers_password(self) -> bool:
        return bool(self.password_blob)

    def password(self) -> str:
        return decrypt_password(self.password_blob)

    def set_password(self, password: str | None) -> None:
        """Save (encrypted) or, with None/"", forget the password."""
        self.password_blob = encrypt_password(password) if password and password_store_available() else ""


def check_group_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValueError("分组名不能为空。")
    if not re.fullmatch(r"[^\s,，;；、]+", name) or re.fullmatch(r"[\d\-~～]+", name):
        raise ValueError("分组名不能含空格或逗号，也不能全是数字，例如 batch1、一车间。")
    return name


@dataclass
class Config:
    profiles: list[Profile] = field(default_factory=list)
    active_profile: str = ""
    groups: dict[str, str] = field(default_factory=dict)
    locations: str = ""
    download_path: str = ""
    browser: str = "edge"
    headless: bool = False
    schedule_time: str = "07:30"
    # daily tasks: {name, time, profile, locations, download_path, browser}
    schedules: list[dict] = field(default_factory=list)
    # 系统关注: tasks that delete the alerts every N minutes: {name, minutes, profile, browser}
    alert_schedules: list[dict] = field(default_factory=list)
    # 系统关注 page address of a site, when the menu does not lead there: {profile: url}
    alert_urls: dict[str, str] = field(default_factory=dict)

    # ------------------------------------------------------------------ profiles
    def profile(self, name: str | None = None) -> Profile | None:
        name = self.active_profile if name is None else name
        return next((p for p in self.profiles if p.name == name), None)

    def upsert_profile(self, profile: Profile) -> None:
        if not profile.name.strip():
            raise ValueError("请给这个站点起个名字，例如“一场”。")
        old = self.profile(profile.name)
        if old is None:
            self.profiles.append(profile)
        else:
            self.profiles[self.profiles.index(old)] = profile
        self.active_profile = profile.name

    def remove_profile(self, name: str) -> None:
        self.profiles = [p for p in self.profiles if p.name != name]
        if self.active_profile == name:
            self.active_profile = self.profiles[0].name if self.profiles else ""

    # ------------------------------------------------------------------ groups
    def set_group(self, name: str, spec: str, old_name: str | None = None) -> None:
        name = check_group_name(name)
        groups = {k: v for k, v in self.groups.items() if k != old_name}
        groups[name] = spec.strip()
        parse_locations(name, groups)  # raises on a typo or a loop
        self.groups = dict(sorted(groups.items(), key=lambda kv: kv[0].casefold()))

    def remove_group(self, name: str) -> None:
        self.groups.pop(name, None)

    # ------------------------------------------------------------------ schedules
    def schedule(self, name: str) -> dict | None:
        return next((s for s in self.schedules if s.get("name") == name), None)

    def set_schedule(self, entry: dict, old_name: str | None = None) -> None:
        names = {old_name, entry["name"]}
        self.schedules = [s for s in self.schedules if s.get("name") not in names] + [entry]
        self.schedules.sort(key=lambda s: (s.get("time", ""), s.get("name", "")))

    def remove_schedule(self, name: str) -> None:
        self.schedules = [s for s in self.schedules if s.get("name") != name]

    def set_alert_schedule(self, entry: dict) -> None:
        self.alert_schedules = [s for s in self.alert_schedules if s.get("name") != entry["name"]] + [entry]
        self.alert_schedules.sort(key=lambda s: s.get("name", ""))

    def remove_alert_schedule(self, name: str) -> None:
        self.alert_schedules = [s for s in self.alert_schedules if s.get("name") != name]

    # ------------------------------------------------------------------ jobs
    def job(self, date_start: str, date_end: str, password: str | None = None) -> Settings:
        profile = self.profile() or Profile(name="")
        return Settings(
            url=profile.url, username=profile.username,
            password=profile.password() if password is None else password,
            locations=self.locations, date_start=date_start, date_end=date_end,
            download_path=self.download_path, browser=self.browser, headless=self.headless,
            groups=dict(self.groups),
        )

    # ------------------------------------------------------------------ file
    def save(self, path: Path | None = None) -> None:
        path = path or config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        path = path or config_path()
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            data = {}
        config = cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__ and k != "profiles"})
        config.profiles = [Profile(**{k: v for k, v in p.items() if k in Profile.__dataclass_fields__})
                           for p in data.get("profiles", []) if isinstance(p, dict) and p.get("name")]
        if not config.profiles and (data.get("url") or data.get("username")):
            # settings of version 0.1.0: one site, password in password.bin
            profile = Profile(name="默认", url=data.get("url", ""), username=data.get("username", ""))
            old_password = path.with_name("password.bin")
            if old_password.exists():
                import base64

                profile.password_blob = base64.b64encode(old_password.read_bytes()).decode("ascii")
            config.profiles.append(profile)
        if not config.profile():
            config.active_profile = config.profiles[0].name if config.profiles else ""
        return config
