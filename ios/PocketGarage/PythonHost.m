// Pocket Garage - an unofficial, modified iOS version of Save Garage.
// Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage). GNU GPL v3; see LICENSE and NOTICE.
//
// Hosts CPython 3.13 (BeeWare Python-Apple-support) the way its iOS testbed does: an isolated config with
// PYTHONHOME = <bundle>/python, UTF-8 mode, no bytecode writes (the bundle is read-only and signed).
#import "PythonHost.h"
#import <Python/Python.h>
#import <UIKit/UIKit.h>
#import <Security/Security.h>
#import <stdatomic.h>
#import <stdlib.h>
#import <string.h>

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
    // CPython 3.13 on iOS always points sys.stdout/stderr at the system log (pylifecycle.c init_apple_streams; no
    // config switch until 3.14). Put them back on fds 1/2, which EngineController sends to Documents/Logs/engine.log,
    // so even pg_boot.py's own start-up errors reach that file.
    PyRun_SimpleString("import sys\n"
                       "if sys.__stdout__ is not None: sys.stdout = sys.__stdout__\n"
                       "if sys.__stderr__ is not None: sys.stderr = sys.__stderr__\n");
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

// ---- Xbox sign-in (Phase 3): the iOS Keychain and the sign-in code sheet, for engine/xbox_cloud/ios_auth.py ----------

static NSString *const PGKeychainService = @"io.github.meehandaniel4.pocketgarage.xbox";
NSString *const PocketGarageDeviceCodeShowNotification = @"PocketGarageDeviceCodeShow";
NSString *const PocketGarageDeviceCodeHideNotification = @"PocketGarageDeviceCodeHide";

// nil when the key isn't UTF-8 (the keys are fixed ASCII names in ios_auth.py)
static NSMutableDictionary *PGKeychainQuery(const char *key) {
    NSString *account = [NSString stringWithUTF8String:key];
    if (!account) return nil;
    return [@{(__bridge id)kSecClass: (__bridge id)kSecClassGenericPassword,
              (__bridge id)kSecAttrService: PGKeychainService,
              (__bridge id)kSecAttrAccount: account} mutableCopy];
}

// Stores (or replaces) one item. Never logs the value.
__attribute__((visibility("default"), used))
int pocketgarage_keychain_set(const char *key, const char *value) {
    if (!key || !value) return -1;
    @autoreleasepool {
        NSData *data = [NSData dataWithBytes:value length:strlen(value)];
        NSMutableDictionary *query = PGKeychainQuery(key);
        if (!query) return -1;
        NSDictionary *update = @{(__bridge id)kSecValueData: data,
                                 (__bridge id)kSecAttrAccessible: (__bridge id)kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly};
        OSStatus status = SecItemUpdate((__bridge CFDictionaryRef)query, (__bridge CFDictionaryRef)update);
        if (status == errSecItemNotFound) {
            [query addEntriesFromDictionary:update];
            status = SecItemAdd((__bridge CFDictionaryRef)query, NULL);
        }
        if (status != errSecSuccess) NSLog(@"[PocketGarage] Keychain write failed (%d)", (int)status);
        return status == errSecSuccess ? 0 : (int)status;
    }
}

// A malloc'd, NUL-terminated copy of the item, or NULL when there is none. Free it with pocketgarage_free.
__attribute__((visibility("default"), used))
char *pocketgarage_keychain_get(const char *key) {
    if (!key) return NULL;
    @autoreleasepool {
        NSMutableDictionary *query = PGKeychainQuery(key);
        if (!query) return NULL;
        query[(__bridge id)kSecReturnData] = @YES;
        query[(__bridge id)kSecMatchLimit] = (__bridge id)kSecMatchLimitOne;
        CFTypeRef found = NULL;
        OSStatus status = SecItemCopyMatching((__bridge CFDictionaryRef)query, &found);
        if (status != errSecSuccess || !found) {
            if (status != errSecItemNotFound) NSLog(@"[PocketGarage] Keychain read failed (%d)", (int)status);
            return NULL;
        }
        NSData *data = (__bridge_transfer NSData *)found;
        char *out = malloc(data.length + 1);
        if (!out) return NULL;
        memcpy(out, data.bytes, data.length);
        out[data.length] = '\0';
        return out;
    }
}

__attribute__((visibility("default"), used))
int pocketgarage_keychain_delete(const char *key) {
    if (!key) return -1;
    @autoreleasepool {
        NSMutableDictionary *query = PGKeychainQuery(key);
        if (!query) return -1;
        OSStatus status = SecItemDelete((__bridge CFDictionaryRef)query);
        return (status == errSecSuccess || status == errSecItemNotFound) ? 0 : (int)status;
    }
}

__attribute__((visibility("default"), used))
void pocketgarage_free(void *p) {
    free(p);
}

static atomic_int PGDeviceCodeCancelled = 0;

// Shows the sign-in code sheet (DeviceCodeSheet.swift observes the notification). The code and link go only to it.
__attribute__((visibility("default"), used))
void pocketgarage_show_device_code(const char *user_code, const char *verify_url) {
    if (!user_code || !verify_url) return;
    atomic_store(&PGDeviceCodeCancelled, 0);
    NSString *code = [NSString stringWithUTF8String:user_code];
    NSString *url = [NSString stringWithUTF8String:verify_url];
    if (!code || !url) return;
    dispatch_async(dispatch_get_main_queue(), ^{
        [[NSNotificationCenter defaultCenter] postNotificationName:PocketGarageDeviceCodeShowNotification
                                                            object:nil
                                                          userInfo:@{@"code": code, @"url": url}];
    });
}

__attribute__((visibility("default"), used))
void pocketgarage_hide_device_code(void) {
    dispatch_async(dispatch_get_main_queue(), ^{
        [[NSNotificationCenter defaultCenter] postNotificationName:PocketGarageDeviceCodeHideNotification object:nil];
    });
}

__attribute__((visibility("default"), used))
int pocketgarage_device_code_cancelled(void) {
    return atomic_load(&PGDeviceCodeCancelled);
}

// The sheet's Cancel button: the Python wait sees it within a quarter second and stops.
__attribute__((visibility("default"), used))
void pocketgarage_device_code_cancel(void) {
    atomic_store(&PGDeviceCodeCancelled, 1);
}
