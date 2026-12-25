import json
import tempfile
import unittest
from pathlib import Path

from launcher import java_manager as jm
from launcher.forge import (build_installer_command, list_forge_builds,
                            parse_forge_version_json, parse_promotions,
                            resolve_forge)
from launcher.loaders import (list_neoforge_builds, parse_fabric_loader_list,
                              parse_fabric_profile, resolve_fabric,
                              resolve_neoforge)

METADATA = """<?xml version="1.0" encoding="UTF-8"?>
<metadata><groupId>net.minecraftforge</groupId><artifactId>forge</artifactId>
<versioning><versions>
<version>1.12.2-14.23.5.2860</version>
<version>1.12.2-14.23.5.2864</version>
<version>1.12.2-14.23.4.2705</version>
<version>1.20.1-47.2.0</version>
</versions></versioning></metadata>"""

NEO_METADATA = """<?xml version="1.0"?>
<metadata><groupId>net.neoforged</groupId><artifactId>neoforge</artifactId>
<versioning><versions>
<version>21.1.199</version><version>21.1.200</version><version>21.1.99</version>
</versions></versioning></metadata>"""


class TestJavaManager(unittest.TestCase):
    def test_component_mapping(self):
        self.assertEqual(jm.major_for("jre-legacy", 0), 8)
        self.assertEqual(jm.major_for("java-runtime-epsilon", 0), 25)
        self.assertEqual(jm.major_for("whatever", 17), 17)  # majorVersion wins

    def test_runtime_dir_names(self):
        self.assertEqual(jm.runtime_dir_name(8), "jre8")
        self.assertEqual(jm.runtime_dir_name(21), "jre21")
        self.assertEqual(jm.runtime_dir_name(25), "jre25")
        with self.assertRaises(ValueError):
            jm.runtime_dir_name(0)

    def test_adoptium_urls_arm64(self):
        url = jm.adoptium_binary_url(21)
        self.assertIn("api.adoptium.net/v3/binary/latest/21/ga/linux/aarch64/jre", url)
        assets = jm.adoptium_assets_url(25)
        self.assertIn("architecture=aarch64", assets)
        self.assertIn("os=linux", assets)
        pinned = jm.temurin_archive_url(17, "17.0.13+11")
        self.assertIn("aarch64_linux", pinned)

    def test_find_java_fake_tree(self):
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "jre21" / "bin" / "java"
            exe.parent.mkdir(parents=True)
            exe.write_text("#!/bin/sh\n")
            self.assertEqual(jm.find_java(21, [Path(td)]), exe)
            self.assertIsNone(jm.find_java(8, [Path(td)]))

    def test_parse_version_output(self):
        self.assertEqual(jm.parse_java_version_output(
            'openjdk version "25.0.1" 2025'), 25)
        self.assertEqual(jm.parse_java_version_output(
            'java version "1.8.0_392"'), 1)


class TestForge(unittest.TestCase):
    def test_list_and_sort(self):
        builds = list_forge_builds(METADATA, "1.12.2")
        self.assertEqual([b.build for b in builds],
                         ["14.23.4.2705", "14.23.5.2860", "14.23.5.2864"])
        self.assertEqual(builds[-1].installer_url,
                         "https://files.minecraftforge.net/maven/net/"
                         "minecraftforge/forge/1.12.2-14.23.5.2864/"
                         "forge-1.12.2-14.23.5.2864-installer.jar")

    def test_promotions_recommended(self):
        promos = parse_promotions(json.dumps(
            {"promos": {"1.12.2-recommended": "1.12.2-14.23.5.2860",
                        "1.12.2-latest": "1.12.2-14.23.5.2864"}}))
        builds = list_forge_builds(METADATA, "1.12.2", promos)
        rec = [b for b in builds if b.recommended]
        self.assertEqual([b.build for b in rec], ["14.23.5.2860"])

    def test_resolve_with_fetcher(self):
        def fetcher(url):
            if "maven-metadata" in url:
                return METADATA
            raise IOError("no promotions endpoint in test")
        b = resolve_forge("1.12.2", fetcher=fetcher)
        self.assertEqual(b.version, "1.12.2-14.23.5.2864")
        b2 = resolve_forge("1.12.2", fetcher=fetcher, build="14.23.5.2860")
        self.assertEqual(b2.build, "14.23.5.2860")
        with self.assertRaises(KeyError):
            resolve_forge("9.9.9", fetcher=fetcher)

    def test_parse_version_json(self):
        text = json.dumps({
            "id": "1.12.2-forge1.12.2-14.23.5.2864", "inheritsFrom": "1.12.2",
            "mainClass": "net.minecraft.launchwrapper.Launch",
            "libraries": [{"name": "net.minecraftforge:forge:1.12.2-14.23.5.2864"}]})
        ver = parse_forge_version_json(text, "1.12.2")
        self.assertEqual(ver.inherits_from, "1.12.2")
        with self.assertRaises(ValueError):
            parse_forge_version_json(json.dumps({"id": "x", "libraries": []}))

    def test_installer_command_not_run(self):
        cmd = build_installer_command("java", "forge-installer.jar", "/tmp/mc")
        self.assertEqual(cmd, ["java", "-jar", "forge-installer.jar",
                               "--installClient", "/tmp/mc"])


class TestFabricNeoForge(unittest.TestCase):
    def test_fabric_parse(self):
        data = [{"loader": {"version": "0.20.1", "stable": True},
                 "intermediary": {"version": "1.20.1"}}]
        builds = parse_fabric_loader_list(data)
        self.assertEqual(builds[0].loader_jar_url,
                         "https://maven.fabricmc.net/net/fabricmc/"
                         "fabric-loader/0.20.1/fabric-loader-0.20.1.jar")
        self.assertIn("/1.20.1/0.20.1/1.20.1/profile/json", builds[0].profile_url)

    def test_fabric_resolve_with_fetcher(self):
        data = [{"loader": {"version": "0.16.0"},
                 "intermediary": {"version": "1.20.1"}}]
        b = resolve_fabric("1.20.1", fetcher=lambda url: data)
        self.assertEqual(b.loader_version, "0.16.0")

    def test_fabric_profile_parse(self):
        ver = parse_fabric_profile(json.dumps(
            {"id": "fabric-loader-0.16.0-1.20.1", "inheritsFrom": "1.20.1",
             "libraries": [{"name": "net.fabricmc:sponge-mixin:0.1"}]}))
        self.assertEqual(ver.inherits_from, "1.20.1")

    def test_neoforge(self):
        builds = list_neoforge_builds(NEO_METADATA, "21.1")
        # 21.1.200 etc all start with "21.1"
        self.assertEqual(builds[-1].version, "21.1.200")
        b = resolve_neoforge("21.1", fetcher=lambda url: NEO_METADATA)
        self.assertIn("neoforge-21.1.200-installer.jar", b.installer_url)
        with self.assertRaises(KeyError):
            resolve_neoforge("9.9", fetcher=lambda url: NEO_METADATA)


if __name__ == "__main__":
    unittest.main()
