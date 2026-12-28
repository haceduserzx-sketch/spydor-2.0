"""Проверка прав уже открытого файла конфигурации в Windows. Права не меняются."""

import ctypes as ct
import msvcrt
from ctypes.wintypes import BOOL, BYTE, DWORD, HANDLE, WORD

P = ct.c_void_p
OUT = ct.POINTER(P)
API = ct.WinDLL("advapi32", use_last_error=True)
KERNEL = ct.WinDLL("kernel32", use_last_error=True)
SYSTEM = "S-1-5-18"
ADMINISTRATORS = "S-1-5-32-544"
OWNER_RIGHTS = "S-1-3-4"


class ACL(ct.Structure):
    _fields_ = [
        ("revision", BYTE),
        ("reserved", BYTE),
        ("size", WORD),
        ("count", WORD),
        ("padding", WORD),
    ]


class AccessRule(ct.Structure):
    _fields_ = [("kind", BYTE), ("flags", BYTE), ("size", WORD), ("mask", DWORD), ("sid", DWORD)]


def _function(lib, name, result, *arguments):
    return ct.WINFUNCTYPE(result, *arguments, use_last_error=True)((name, lib))


_current_process = _function(KERNEL, "GetCurrentProcess", HANDLE)
_close = _function(KERNEL, "CloseHandle", BOOL, HANDLE)
_free = _function(KERNEL, "LocalFree", P, P)
_token = _function(API, "OpenProcessToken", BOOL, HANDLE, DWORD, OUT)
_info = _function(API, "GetTokenInformation", BOOL, HANDLE, DWORD, P, DWORD, ct.POINTER(DWORD))
_security = _function(API, "GetSecurityInfo", DWORD, HANDLE, DWORD, DWORD, OUT, OUT, OUT, OUT, OUT)
_rule = _function(API, "GetAce", BOOL, P, DWORD, OUT)
_string_sid = _function(API, "ConvertSidToStringSidW", BOOL, P, OUT)


def _sid(pointer):
    result = P()
    if not pointer or not _string_sid(pointer, ct.byref(result)):
        raise PermissionError
    try:
        return ct.wstring_at(result)
    finally:
        _free(result)


def _current_user():
    token = HANDLE()
    if not _token(_current_process(), 0x0008, ct.byref(token)):  # TOKEN_QUERY
        raise PermissionError
    try:
        size = DWORD()
        _info(token, 1, None, 0, ct.byref(size))  # TokenUser, размер TOKEN_USER
        if not size.value:
            raise PermissionError
        data = ct.create_string_buffer(size.value)
        if not _info(token, 1, data, size, ct.byref(size)):
            raise PermissionError
        return _sid(P.from_buffer(data))
    finally:
        _close(token)


def private_acl(stream):
    handle = msvcrt.get_osfhandle(stream.fileno())
    owner, dacl, descriptor = P(), P(), P()
    # SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
    if _security(
        handle, 1, 0x05, ct.byref(owner), None, ct.byref(dacl), None, ct.byref(descriptor)
    ):
        return False
    try:
        allowed = {_current_user(), SYSTEM, ADMINISTRATORS}
        if not dacl or _sid(owner) not in allowed:
            return False
        allowed.add(OWNER_RIGHTS)
        for index in range(ACL.from_address(dacl.value).count):
            pointer = P()
            if not _rule(dacl, index, ct.byref(pointer)) or not pointer:
                return False
            rule = AccessRule.from_address(pointer.value)
            if rule.kind == 1 or rule.flags & 0x08:  # DENY и INHERIT_ONLY не предоставляют доступ
                continue
            if rule.kind != 0 or rule.size < ct.sizeof(AccessRule):
                return False  # Другие виды ACE у приватного TOML требуют ручной проверки.
            if _sid(pointer.value + AccessRule.sid.offset) not in allowed:
                return False
        return True
    finally:
        _free(descriptor)
