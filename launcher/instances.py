"""Instances: isolated gameDirs sharing one download cache.

An instance is a small JSON record {name, mcVersion, loader, loaderVersion,
jvmProfile, gameDir, width, height} plus the standard Minecraft folders
(saves/, mods/, config/, resourcepacks/, shaderpacks/). Libraries, assets
and JREs are NOT per-instance; they live in the shared cache / runtimes.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import List, Optional

LOADERS = ("vanilla", "forge", "fabric", "neoforge")
GAME_SUBDIRS = ("saves", "mods", "config", "resourcepacks", "shaderpacks",
                "screenshots", "logs")


@dataclass
class Instance:
    name: str
    mc_version: str
    loader: str = "vanilla"            # vanilla | forge | fabric | neoforge
    loader_version: str = ""           # e.g. forge build "1.12.2-14.23.5.2864"
    jvm_profile: str = "balanced"      # maxfps | balanced | quality
    game_dir: str = ""                 # absolute or relative to instances root
    width: int = 854
    height: int = 480
    username: str = "Player"
    server: str = ""                 # optional quick-play multiplayer address

    def to_dict(self) -> dict:
        # JSON record uses camelCase keys (mcVersion, loaderVersion, ...)
        return {"name": self.name, "mcVersion": self.mc_version,
                "loader": self.loader, "loaderVersion": self.loader_version,
                "jvmProfile": self.jvm_profile, "gameDir": self.game_dir,
                "width": self.width, "height": self.height,
                "username": self.username, "server": self.server}

    @classmethod
    def from_dict(cls, d: dict) -> "Instance":
        # accept camelCase (file format) and snake_case (programmatic dicts)
        def pick(*keys, default=""):
            for k in keys:
                if k in d and d[k] not in (None, ""):
                    return d[k]
            return default
        return cls(name=d["name"],
                   mc_version=pick("mcVersion", "mc_version"),
                   loader=pick("loader", default="vanilla"),
                   loader_version=pick("loaderVersion", "loader_version"),
                   jvm_profile=pick("jvmProfile", "jvm_profile",
                                    default="balanced"),
                   game_dir=pick("gameDir", "game_dir"),
                   width=int(pick("width", default=854) or 854),
                   height=int(pick("height", default=480) or 480),
                   username=pick("username", default="Player"),
                    server=pick("server", default=""))

    # camelCase aliases mirroring the JSON record
    @property
    def mcVersion(self):  # noqa: N802
        return self.mc_version


def instances_root(home) -> Path:
    return Path(home) / "instances"


def instance_dir(home, name: str) -> Path:
    return instances_root(home) / name


def instance_json_path(home, name: str) -> Path:
    return instance_dir(home, name) / "instance.json"


def create_instance(home, name: str, mc_version: str, loader: str = "vanilla",
                    loader_version: str = "", jvm_profile: str = "balanced",
                    width: int = 854, height: int = 480,
                    username: str = "Player",
                    game_dir: Optional[str] = None) -> Instance:
    if loader not in LOADERS:
        raise ValueError(f"unknown loader {loader!r}; expected one of {LOADERS}")
    if not mc_version:
        raise ValueError("mc_version is required")
    idir = instance_dir(home, name)
    gdir = Path(game_dir) if game_dir else idir / "game"
    inst = Instance(name=name, mc_version=mc_version, loader=loader,
                    loader_version=loader_version, jvm_profile=jvm_profile,
                    game_dir=str(gdir), width=width, height=height,
                    username=username)
    idir.mkdir(parents=True, exist_ok=True)
    gdir.mkdir(parents=True, exist_ok=True)
    for sub in GAME_SUBDIRS:
        (gdir / sub).mkdir(parents=True, exist_ok=True)
    save_instance(home, inst)
    return inst


def save_instance(home, inst: Instance) -> Path:
    path = instance_json_path(home, inst.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(inst.to_dict(), indent=2) + "\n", encoding="utf-8")
    return path


def load_instance(home, name: str) -> Instance:
    path = instance_json_path(home, name)
    return Instance.from_dict(json.loads(path.read_text(encoding="utf-8")))


def list_instances(home) -> List[str]:
    root = instances_root(home)
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir()
                  if p.is_dir() and (p / "instance.json").is_file())
