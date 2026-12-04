from __future__ import annotations

from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
ISS_PATH = ROOT / "installer" / "新疆消化内镜AI工作站.iss"
BUILD_PATH = ROOT / "build_installer.ps1"
EXE_BUILD_PATH = ROOT / "build_exe.ps1"
RELEASE_TEST_PATH = ROOT / "scripts" / "run_release_tests.ps1"
README_PATH = ROOT / "README_运行说明.txt"
LANGUAGE_PATH = ROOT / "installer" / "ChineseSimplified.isl"
ONE_CLICK_PATH = ROOT / "一键打包.bat"


class InstallerContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.iss = ISS_PATH.read_text(encoding="utf-8")
        cls.build = BUILD_PATH.read_text(encoding="utf-8")
        cls.exe_build = EXE_BUILD_PATH.read_text(encoding="utf-8")
        cls.release_tests = RELEASE_TEST_PATH.read_text(encoding="utf-8")
        cls.readme = README_PATH.read_text(encoding="utf-8")
        cls.language = LANGUAGE_PATH.read_text(encoding="utf-8-sig")
        cls.one_click = ONE_CLICK_PATH.read_text(encoding="utf-8")

    def test_single_chinese_inno_setup_project(self) -> None:
        self.assertIn('AppName={#AppName}', self.iss)
        self.assertIn('MessagesFile: "{#LanguageFile}"', self.iss)
        self.assertIn('LanguageName=简体中文', self.language)
        self.assertIn('6753BE2C5E2740D859900FD902824DB2EC568DA5C5B52486524C9762D778B0B0', self.build)
        self.assertIn('OutputBaseFilename=新疆消化内镜AI工作站_安装程序', self.iss)
        self.assertIn('DiskSpanning=no', self.iss)
        self.assertNotIn('.vbs', self.iss.lower())

    def test_current_user_windows_x64_install_contract(self) -> None:
        self.assertIn('DefaultDirName={localappdata}\\Programs\\{#AppName}', self.iss)
        self.assertIn('PrivilegesRequired=lowest', self.iss)
        self.assertIn('ArchitecturesAllowed=x64', self.iss)
        self.assertIn('MinVersion=10.0.10240', self.iss)
        self.assertIn('DisableDirPage=no', self.iss)
        self.assertIn('Uninstallable=yes', self.iss)

    def test_shortcuts_uninstall_and_post_install_launch(self) -> None:
        self.assertIn('Name: "desktopicon"', self.iss)
        self.assertIn('{autodesktop}', self.iss)
        self.assertIn('{group}\\{#AppName}', self.iss)
        self.assertIn('{group}\\卸载{#AppName}', self.iss)
        self.assertIn('Filename: "{uninstallexe}"', self.iss)
        self.assertIn('postinstall', self.iss)

    def test_onedir_is_recursively_preserved_with_lzma2(self) -> None:
        self.assertIn('Source: "{#SourceDir}\\*"', self.iss)
        self.assertIn('recursesubdirs', self.iss)
        self.assertIn('createallsubdirs', self.iss)
        self.assertIn('Compression=lzma2/max', self.iss)
        self.assertIn('SolidCompression=yes', self.iss)

    def test_build_preflight_covers_all_medical_runtime_assets(self) -> None:
        required = (
            "endoscopy_multiclass_current_best.pt",
            "endoscopy_polyp_specialist_v23.pt",
            "endoscopy_multiclass_v15_recovered_candidate.pt",
            "endoscopy_v24_ensemble_runtime.py",
            "PP-OCRv5_mobile_det\\config.json",
            "PP-OCRv5_mobile_det\\inference.pdiparams",
            "PP-OCRv5_mobile_rec\\config.json",
            "PP-OCRv5_mobile_rec\\inference.pdiparams",
            'Join-Path $SourceDir "_internal"',
        )
        for asset in required:
            with self.subTest(asset=asset):
                self.assertIn(asset, self.build)

    def test_stale_executable_cannot_enter_installer(self) -> None:
        for script in (self.build, self.exe_build):
            self.assertIn("5p6E5bu65riF5Y2VLmpzb24=", script)
            self.assertIn("Get-RelativeBuildPath", script)
            self.assertNotIn("[System.IO.Path]::GetRelativePath", script)
        self.assertIn("源码已在 EXE 构建后变化", self.build)
        self.assertIn("executable_sha256", self.build)
        self.assertIn("禁止把旧 EXE 打进安装包", self.build)
        self.assertIn("dist_files", self.build)
        self.assertIn("onedir 文件数量与构建清单不一致", self.build)
        self.assertIn("Assert-SourceSnapshot", self.exe_build)
        self.assertIn("Source changed during the EXE build", self.exe_build)

    def test_build_is_offline_non_destructive_and_hashes_one_exe(self) -> None:
        lower = self.build.lower()
        for forbidden in (
            "invoke-webrequest",
            "start-bitstransfer",
            "curl.exe",
            "wget.exe",
            ".vbs",
            "remove-item",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, lower)
        self.assertIn('Find-Iscc', self.build)
        self.assertIn('Get-FileHash', self.build)
        self.assertIn('SHA256', self.build)
        self.assertIn('不会静默分卷', self.build)
        self.assertIn('release', self.build)

    def test_real_compressed_size_decides_single_exe_limit(self) -> None:
        self.assertIn('$DetectedMinor -lt 5', self.build)
        self.assertIn('需要 Inno Setup 6.5 或更高的 6.x 版本', self.build)
        self.assertNotIn('$SourceBytes -gt', self.build)
        self.assertNotIn('$SourceBytes -ge $MaxSetupBytes', self.build)
        self.assertIn('源目录未压缩大小约', self.build)
        self.assertIn('$MaxSetupBytes = 4000000000L', self.build)
        self.assertIn('$InstallerSize -ge $MaxSetupBytes', self.build)
        self.assertIn('真实压缩后的单一安装程序必须小于 4GB', self.build)
        self.assertIn('_installer_staging', self.build)
        self.assertLess(
            self.build.index('$Candidates ='),
            self.build.index('$Command = Get-Command'),
        )
        self.assertLess(
            self.build.index('& $IsccPath @CompilerArguments'),
            self.build.index('$InstallerSize -ge $MaxSetupBytes'),
        )

    def test_readme_explains_python_free_installer_flow(self) -> None:
        self.assertIn('新疆消化内镜AI工作站_安装程序.exe', self.readme)
        self.assertIn('无需安装 Python', self.readme)
        self.assertIn('build_installer.ps1', self.readme)

    def test_one_click_build_produces_final_installer(self) -> None:
        self.assertIn("build_exe.ps1", self.one_click)
        self.assertIn("build_installer.ps1", self.one_click)
        self.assertLess(
            self.one_click.index("build_exe.ps1"),
            self.one_click.index("build_installer.ps1"),
        )
        self.assertIn("release\\新疆消化内镜AI工作站_安装程序.exe", self.one_click)

    def test_exe_build_requires_isolated_core_and_gui_release_tests(self) -> None:
        self.assertIn("run_release_tests.ps1", self.exe_build)
        self.assertIn("CoreModules", self.release_tests)
        self.assertIn("GuiModules", self.release_tests)
        for module in (
            "tests.test_ocr_runtime",
            "tests.test_inference_safety",
            "tests.test_primary_navigation",
            "tests.test_signed_report_workflow",
        ):
            self.assertIn(module, self.release_tests)
        self.assertIn("requirements-lock-win-py310.txt", self.exe_build)
        self.assertIn('$env:YOLO_AUTOINSTALL = "false"', self.exe_build)
        self.assertNotIn("--collect-all ultralytics", self.exe_build)
        self.assertIn("ENDOSCOPY_AI_IMAGE_SELF_TEST", self.exe_build)
        self.assertIn("Running packaged EXE three-model inference self-test", self.exe_build)

    def test_ocr_release_gate_requires_real_multi_sample_validation(self) -> None:
        installer_validation = (ROOT / "validate_installer_release.ps1").read_text(
            encoding="utf-8"
        )
        for script in (self.exe_build, installer_validation):
            with self.subTest(script=script):
                self.assertIn("OcrValidationSources", script)
        self.assertIn("at least 4 real Chinese report images and 1 real PDF", self.exe_build)
        self.assertIn("至少 4 张", installer_validation)
        self.assertIn("1 份 PDF", installer_validation)
        self.assertIn("validate_ocr_release.py", self.exe_build)
        self.assertIn("--minimum-report-images", self.exe_build)
        self.assertIn("--minimum-pdfs", self.exe_build)
        self.assertIn("Running packaged EXE OCR release gate for every validated report", self.exe_build)
        self.assertIn("Resolve-OcrReleaseSources", installer_validation)

    def test_packaged_self_tests_are_not_inherited_by_worker_processes(self) -> None:
        for variable in (
            "ENDOSCOPY_AI_OCR_SELF_TEST",
            "ENDOSCOPY_AI_OCR_SELF_TEST_RESULT",
            "ENDOSCOPY_AI_OCR_SELF_TEST_IMAGE",
            "ENDOSCOPY_AI_IMAGE_SELF_TEST",
            "ENDOSCOPY_AI_IMAGE_SELF_TEST_RESULT",
            "ENDOSCOPY_AI_IMAGE_SELF_TEST_IMAGE",
        ):
            with self.subTest(variable=variable):
                self.assertIn(f'os.environ.pop("{variable}"', self.exe_build)


if __name__ == "__main__":
    unittest.main()
