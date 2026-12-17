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

NS_ASSUME_NONNULL_END
