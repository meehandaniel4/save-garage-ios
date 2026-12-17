// Pocket Garage - an unofficial, modified iOS version of Save Garage.
// Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage). GNU GPL v3; see LICENSE and NOTICE.
#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

/// Runs the embedded CPython interpreter, once per app launch, on its own thread.
@interface PythonHost : NSObject

/// Starts Python on a background thread with a large stack and runs the boot script at `bootScript`.
/// `env` is copied into the process environment first (the engine reads SAVEGARAGE_* at import).
/// `onExit` is called (on the Python thread) with the interpreter's exit code if the engine ever stops.
+ (void)startWithBootScript:(NSString *)bootScript
                 pythonHome:(NSString *)pythonHome
                 searchPaths:(NSArray<NSString *> *)searchPaths
                 environment:(NSDictionary<NSString *, NSString *> *)env
                      onExit:(void (^)(int code))onExit;

@end

// Xbox sign-in (Phase 3): C functions the engine calls through ctypes.CDLL(None) (engine/xbox_cloud/ios_auth.py).
// Keychain items: service "io.github.meehandaniel4.pocketgarage.xbox", this device only, after first unlock.
// Return 0 on success. pocketgarage_keychain_get returns a malloc'd copy (free it with pocketgarage_free) or NULL.
int pocketgarage_keychain_set(const char *key, const char *value);
char *_Nullable pocketgarage_keychain_get(const char *key);
int pocketgarage_keychain_delete(const char *key);
void pocketgarage_free(void *_Nullable p);

// The Microsoft sign-in code sheet (DeviceCodeSheet.swift). The code and link go to the screen only, never to a log.
// show resets the cancelled flag; the sheet's Cancel calls pocketgarage_device_code_cancel, which Python polls.
void pocketgarage_show_device_code(const char *user_code, const char *verify_url);
void pocketgarage_hide_device_code(void);
int pocketgarage_device_code_cancelled(void);
void pocketgarage_device_code_cancel(void);

// Notification names the sheet observes (posted on the main queue). userInfo of Show: @"code", @"url".
extern NSString *const PocketGarageDeviceCodeShowNotification;
extern NSString *const PocketGarageDeviceCodeHideNotification;

NS_ASSUME_NONNULL_END
