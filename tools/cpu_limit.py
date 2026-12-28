"""Restrict this check process and its future children, never another running session."""
import os


def limit_cpus(count: int) -> list[int]:
    if count < 1:
        raise ValueError('CPU limit must be positive')
    if hasattr(os, 'sched_getaffinity'):
        chosen = sorted(os.sched_getaffinity(0))[:count]
        os.sched_setaffinity(0, chosen)
        actual = sorted(os.sched_getaffinity(0))
    elif os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        api = ctypes.WinDLL('kernel32', use_last_error=True)
        mask_type = ctypes.c_size_t
        api.GetCurrentProcess.restype = wintypes.HANDLE
        api.GetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.POINTER(mask_type), ctypes.POINTER(mask_type)]
        api.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, mask_type]
        handle = api.GetCurrentProcess()
        process_mask, system_mask = mask_type(), mask_type()
        if not api.GetProcessAffinityMask(handle, ctypes.byref(process_mask), ctypes.byref(system_mask)):
            raise ctypes.WinError(ctypes.get_last_error())
        chosen = [i for i in range(ctypes.sizeof(mask_type) * 8) if process_mask.value & (1 << i)][:count]
        if not api.SetProcessAffinityMask(handle, sum(1 << i for i in chosen)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not api.GetProcessAffinityMask(handle, ctypes.byref(process_mask), ctypes.byref(system_mask)):
            raise ctypes.WinError(ctypes.get_last_error())
        actual = [i for i in range(ctypes.sizeof(mask_type) * 8) if process_mask.value & (1 << i)]
    else:
        raise RuntimeError('This platform cannot enforce the CPU limit; run this check on Linux or Windows')
    if actual != chosen or not actual or len(actual) > count:
        raise RuntimeError('CPU affinity was not applied')
    return actual
