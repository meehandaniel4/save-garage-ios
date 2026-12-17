// Pocket Garage - an unofficial, modified iOS version of Save Garage.
// Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage). GNU GPL v3; see LICENSE and NOTICE.
//
// Hosts CPython 3.13 (BeeWare Python-Apple-support) the way its iOS testbed does: an isolated config with
// PYTHONHOME = <bundle>/python, UTF-8 mode, no bytecode writes (the bundle is read-only and signed).
#import "PythonHost.h"
#import <Python/Python.h>
#import <UIKit/UIKit.h>

@implementation PythonHost

static BOOL started = NO;

+ (void)startWithBootScript:(NSString *)bootScript
                 pythonHome:(NSString *)pythonHome
                 searchPaths:(NSArray<NSString *> *)searchPaths
                 environment:(NSDictionary<NSString *, NSString *> *)env
                      onExit:(void (^)(int code))onExit {
    @synchronized (self) {
        if (started) return;
        started = YES;
    }
    [env enumerateKeysAndObjectsUsingBlock:^(NSString *k, NSString *v, BOOL *stop) {
        setenv(k.UTF8String, v.UTF8String, 1);
    }];
    NSThread *t = [[NSThread alloc] initWithBlock:^{
        int code = [self runBootScript:bootScript home:pythonHome paths:searchPaths];
        NSLog(@"[PocketGarage] Python exited with %d", code);
        if (onExit) onExit(code);
    }];
    t.name = @"python-engine";
    t.stackSize = 16 * 1024 * 1024;   // the engine's parsers recurse; the default 512 KB isn't enough
    [t start];
}

+ (int)runBootScript:(NSString *)bootScript home:(NSString *)home paths:(NSArray<NSString *> *)paths {
    PyStatus status;
    PyPreConfig preconfig;
    PyConfig config;
    wchar_t *w;

    PyPreConfig_InitIsolatedConfig(&preconfig);
    PyConfig_InitIsolatedConfig(&config);
    preconfig.utf8_mode = 1;
    config.buffered_stdio = 0;
    config.write_bytecode = 0;
    config.install_signal_handlers = 0;   // the app owns signals; Python only runs threads here

    status = Py_PreInitialize(&preconfig);
    if (PyStatus_Exception(status)) { NSLog(@"[PocketGarage] pre-init failed: %s", status.err_msg); PyConfig_Clear(&config); return 101; }

    w = Py_DecodeLocale(home.UTF8String, NULL);
    status = PyConfig_SetString(&config, &config.home, w);
    PyMem_RawFree(w);
    if (PyStatus_Exception(status)) { NSLog(@"[PocketGarage] home failed: %s", status.err_msg); PyConfig_Clear(&config); return 102; }

    w = Py_DecodeLocale(bootScript.UTF8String, NULL);
    status = PyConfig_SetString(&config, &config.run_filename, w);
    PyMem_RawFree(w);
    if (PyStatus_Exception(status)) { NSLog(@"[PocketGarage] run_filename failed: %s", status.err_msg); PyConfig_Clear(&config); return 103; }

    status = PyConfig_Read(&config);
    if (PyStatus_Exception(status)) { NSLog(@"[PocketGarage] config read failed: %s", status.err_msg); PyConfig_Clear(&config); return 104; }

    for (NSInteger i = paths.count - 1; i >= 0; i--) {
        w = Py_DecodeLocale(paths[i].UTF8String, NULL);
        status = PyWideStringList_Insert(&config.module_search_paths, 0, w);
        PyMem_RawFree(w);
        if (PyStatus_Exception(status)) { NSLog(@"[PocketGarage] sys.path failed"); PyConfig_Clear(&config); return 105; }
    }

    status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) { NSLog(@"[PocketGarage] init failed: %s", status.err_msg); return 106; }
    return Py_RunMain();
}

@end

// Called from the engine (pg_boot.py, through ctypes) when the page asks to show a folder: Files opens at it.
__attribute__((visibility("default"), used))
void pocketgarage_open_folder(const char *path) {
    if (!path) return;
    NSString *p = [NSString stringWithUTF8String:path];
    dispatch_async(dispatch_get_main_queue(), ^{
        NSURLComponents *c = [NSURLComponents new];
        c.scheme = @"shareddocuments";
        c.path = p;
        NSURL *url = c.URL;
        if (url) [[UIApplication sharedApplication] openURL:url options:@{} completionHandler:nil];
    });
}
