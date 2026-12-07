"""Windows-owned process tree lifetime; Linux uses a new process session."""
import os


class ProcessTree:
    def __init__(self):
        self.job = None
        if os.name != 'nt': return
        import ctypes
        from ctypes import wintypes
        class BasicLimits(ctypes.Structure):
            _fields_ = [('processTime',ctypes.c_longlong),('jobTime',ctypes.c_longlong),
                ('flags',wintypes.DWORD),('minWorkingSet',ctypes.c_size_t),('maxWorkingSet',ctypes.c_size_t),
                ('activeLimit',wintypes.DWORD),('affinity',ctypes.c_size_t),('priority',wintypes.DWORD),('scheduling',wintypes.DWORD)]
        class IoCounters(ctypes.Structure):
            _fields_ = [(name,ctypes.c_ulonglong) for name in ['readCount','writeCount','otherCount','readBytes','writeBytes','otherBytes']]
        class ExtendedLimits(ctypes.Structure):
            _fields_ = [('basic',BasicLimits),('io',IoCounters),('processMemory',ctypes.c_size_t),
                ('jobMemory',ctypes.c_size_t),('peakProcessMemory',ctypes.c_size_t),('peakJobMemory',ctypes.c_size_t)]
        kernel = ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p,wintypes.LPCWSTR]
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD]
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE,wintypes.HANDLE]
        kernel.TerminateJobObject.argtypes = [wintypes.HANDLE,wintypes.UINT]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        job = kernel.CreateJobObjectW(None,None)
        if not job: raise OSError('PROCESS_TREE_UNAVAILABLE')
        limits = ExtendedLimits(); limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job,9,ctypes.byref(limits),ctypes.sizeof(limits)):
            kernel.CloseHandle(job); raise OSError('PROCESS_TREE_UNAVAILABLE')
        self.job = job; self.kernel = kernel

    def assign(self,process):
        if self.job is not None and not self.kernel.AssignProcessToJobObject(self.job,int(process._handle)):
            process.kill(); self.close(); raise OSError('PROCESS_TREE_UNAVAILABLE')

    def stop(self):
        if self.job is not None: self.kernel.TerminateJobObject(self.job,1)

    def close(self):
        if self.job is not None: self.kernel.CloseHandle(self.job); self.job = None
