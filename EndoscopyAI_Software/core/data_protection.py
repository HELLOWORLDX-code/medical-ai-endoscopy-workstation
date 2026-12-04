from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import os
import secrets
from typing import Final


PROTECTED_PREFIX: Final[str] = "dpapi:v1:"
_ENTROPY: Final[bytes] = b"cn.xinjiang.endoscopy.medical-ai-workstation|exam-store|v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class DataProtectionError(RuntimeError):
    """Raised when protected clinical data cannot be safely encrypted or read."""


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _blob(value: bytes) -> tuple[_DataBlob, object]:
    buffer = ctypes.create_string_buffer(value)
    pointer = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))
    return _DataBlob(len(value), pointer), buffer


class WindowsUserDataProtector:
    """Protect text with Windows DPAPI, bound to the current user profile."""

    def __init__(self, *, required: bool = False) -> None:
        self.required = required
        self.enabled = os.name == "nt"
        self.verified = False
        if required and not self.enabled:
            raise DataProtectionError("当前正式运行模式要求 Windows 用户级数据加密。")
        if self.enabled:
            self._verify_round_trip()
            self.verified = True

    @property
    def mode(self) -> str:
        return "windows_user_dpapi_v1" if self.verified else "development_plaintext"

    def _verify_round_trip(self) -> None:
        probe = secrets.token_bytes(32)
        encrypted = self._protect(probe)
        if encrypted == probe or self._unprotect(encrypted) != probe:
            raise DataProtectionError("Windows 数据保护服务自检失败，已阻止病例库启动。")

    def protect_text(self, value: object) -> str:
        text = str(value or "")
        if not text or text.startswith(PROTECTED_PREFIX):
            return text
        if not self.enabled:
            if self.required:
                raise DataProtectionError("Windows DPAPI 不可用，已阻止写入敏感病例数据。")
            return text
        encrypted = self._protect(text.encode("utf-8"))
        return PROTECTED_PREFIX + base64.b64encode(encrypted).decode("ascii")

    def unprotect_text(self, value: object) -> str:
        text = str(value or "")
        if not text.startswith(PROTECTED_PREFIX):
            return text
        if not self.enabled:
            raise DataProtectionError("该病例数据受 Windows 用户保护，当前环境无法解密。")
        encoded = text[len(PROTECTED_PREFIX) :]
        try:
            encrypted = base64.b64decode(encoded, validate=True)
            return self._unprotect(encrypted).decode("utf-8")
        except DataProtectionError:
            raise
        except Exception as exc:
            raise DataProtectionError("病例数据密文损坏或不属于当前 Windows 用户。") from exc

    @staticmethod
    def _crypt32() -> object:
        try:
            crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
            crypt32.CryptProtectData.argtypes = [
                ctypes.POINTER(_DataBlob),
                wintypes.LPCWSTR,
                ctypes.POINTER(_DataBlob),
                ctypes.c_void_p,
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.POINTER(_DataBlob),
            ]
            crypt32.CryptProtectData.restype = wintypes.BOOL
            crypt32.CryptUnprotectData.argtypes = [
                ctypes.POINTER(_DataBlob),
                ctypes.c_void_p,
                ctypes.POINTER(_DataBlob),
                ctypes.c_void_p,
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.POINTER(_DataBlob),
            ]
            crypt32.CryptUnprotectData.restype = wintypes.BOOL
            return crypt32
        except Exception as exc:
            raise DataProtectionError("无法加载 Windows 数据保护服务。") from exc

    @staticmethod
    def _local_free(pointer: object) -> None:
        if pointer:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p
            kernel32.LocalFree(ctypes.cast(pointer, ctypes.c_void_p))

    def _protect(self, value: bytes) -> bytes:
        input_blob, input_buffer = _blob(value)
        entropy_blob, entropy_buffer = _blob(_ENTROPY)
        output_blob = _DataBlob()
        crypt32 = self._crypt32()
        success = crypt32.CryptProtectData(
            ctypes.byref(input_blob),
            "医学AI肠道工作站病例数据",
            ctypes.byref(entropy_blob),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(output_blob),
        )
        _ = (input_buffer, entropy_buffer)
        if not success:
            raise DataProtectionError(f"Windows 病例数据加密失败，错误码 {ctypes.get_last_error()}。")
        try:
            return ctypes.string_at(output_blob.pbData, output_blob.cbData)
        finally:
            self._local_free(output_blob.pbData)

    def _unprotect(self, value: bytes) -> bytes:
        input_blob, input_buffer = _blob(value)
        entropy_blob, entropy_buffer = _blob(_ENTROPY)
        output_blob = _DataBlob()
        crypt32 = self._crypt32()
        success = crypt32.CryptUnprotectData(
            ctypes.byref(input_blob),
            None,
            ctypes.byref(entropy_blob),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(output_blob),
        )
        _ = (input_buffer, entropy_buffer)
        if not success:
            raise DataProtectionError("病例数据不属于当前 Windows 用户或密文已经损坏。")
        try:
            return ctypes.string_at(output_blob.pbData, output_blob.cbData)
        finally:
            self._local_free(output_blob.pbData)
