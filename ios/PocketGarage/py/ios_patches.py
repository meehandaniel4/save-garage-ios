# Pocket Garage - an unofficial, modified iOS version of Save Garage.
# Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage). GNU GPL v3; see LICENSE and NOTICE.
"""iOS-only adjustments that live outside the engine, so `git merge upstream/main` never conflicts with them.
Each one is small and says why."""
import os
import sys


class _ControllerOs:
    """controller.py's `os`, as seen from inside that module only. Upstream gates the Xbox cloud branch on
    os.name == 'nt' (public()'s 'supported', and two checks in dispatch()), because its only sign-in was the Windows
    Xbox app. On iOS the branch signs in with engine/xbox_cloud/ios_auth.py instead, so that module reads 'nt' there;
    everything else is the real os module. Upstream's own tests swap controller.os the same way."""
    name = 'nt'

    def __getattr__(self, attr):
        if attr == 'startfile':             # no Windows shell here: open_in_file_manager is replaced below
            raise AttributeError(attr)
        return getattr(os, attr)


def xbox_on_ios():
    return sys.platform == 'ios' or os.environ.get('PG_FORCE_IOS_XBOX') == '1'


def _open_in_files(path):
    """controller.open_in_file_manager on iOS: the Files app at the folder (app.SHELL_OPEN, set by pg_boot.py)."""
    opener = getattr(sys.modules.get('app'), 'SHELL_OPEN', None)
    if opener is None:
        raise OSError('no folder opener on this device')
    opener(path)


def patch_xbox():
    """Phase 3: the Xbox cloud branch signs in with Microsoft's device-code flow (ios_auth) instead of the Windows
    Xbox app broker. transport.py, storage.py, discovery.py and controller.py run unchanged."""
    from xbox_cloud import controller, ios_auth, native_bridge

    controller.os = _ControllerOs()
    controller.open_in_file_manager = _open_in_files

    def broker_for(self, target=None):
        return ios_auth.start(target, data_dir=self.root, log=self.app.log, cancel=getattr(self.app, 'CANCEL', None))

    def ask_backup_dir(self):
        # no folder picker on iOS: Back up puts the copy in the app's own Documents (Files > Pocket Garage)
        folder = self.app.DATA / 'xbox-cloud' / 'backups'
        folder.mkdir(parents=True, exist_ok=True)
        return str(folder)

    original_dispatch = controller.Controller.dispatch

    def dispatch(self, action, body):
        if action == 'app':                 # "Open Xbox app": there is none to open on iOS
            raise self.app.Fail('xbox_app_not_found', 'There is no Xbox app on iOS: Pocket Garage signs in with a '
                                                      'Microsoft code instead')
        if action == 'signout':             # Pocket Garage only: forget the Xbox sign-in kept in the Keychain
            with self.app.LOCK:
                if self.app.JOB.get('status') == 'running' and str(self.app.JOB.get('kind', '')).startswith('xbox-'):
                    raise self.app.Fail('busy')
                self.close()
                self.identity = self.target = None
                self.games = []
                ios_auth.forget()
            return {'signedOut': True}
        return original_dispatch(self, action, body)

    controller.Controller.broker_for = broker_for
    controller.Controller._ask_backup_dir = ask_backup_dir
    controller.Controller.dispatch = dispatch
    # a failed Xbox job's log line asks Windows whether Save Garage runs as administrator; say what runs here instead
    native_bridge.admin_line = lambda broker=None: 'Pocket Garage on iOS: Microsoft device-code sign-in'


def apply():
    if xbox_on_ios():
        patch_xbox()
