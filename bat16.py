import sys, threading, time, os, re, json, subprocess
from functools import lru_cache
from ctypes import wintypes, POINTER, HRESULT
import ctypes, pygetwindow as gw, keyboard, psutil
import win32gui, win32con, win32ui, win32api, win32process
import comtypes, comtypes.client
from comtypes import GUID
from pynput import mouse
from PyQt5 import QtWidgets, QtCore, QtGui

try:
    from ahk import AHK
    AHK_AVAILABLE = True
except ImportError:
    AHK_AVAILABLE = False

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except:pass

PERMANENTLY_HIDDEN_WINDOWS = ["TextInputHost.exe|*","SearchApp.exe|*","ShellExperienceHost.exe|*","SystemSettings.exe|Settings"]
CLSID_VDM = GUID("{AA509086-5CA9-4C25-8F95-589D3C07B48A}")
IID_IVDM = GUID("{A5CD92FF-29BE-454C-8D04-D82879FB3F1B}")
DEFAULT_SHORTCUTS = ['a', 's', 'd', 'f', 'z', 'x', 'c', 'v', 'q', 'w', 'e', 'r', 'l', 'k', 'j', 'm', 'p', 'o', 'i', 'u', '0', '1', '2', '3', '4', '5', '6', '7', '8', '9']
_window_cache, _cache_timestamp, _cache_lock = [], 0, threading.Lock()
_CACHE_DURATION, _icon_cache, _icon_cache_lock = 0.5, {}, threading.Lock()
_mouse_listener, _side_button_listener, user32 = None, None, ctypes.windll.user32

def run_as_admin():
    if ctypes.windll.shell32.IsUserAnAdmin():
        return True
    try:
        if (result := ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, " ".join([f'"{arg}"' for arg in sys.argv]), None, 1)) > 32:
            sys.exit()
    except:pass
    return False

@lru_cache(maxsize=256)
def _cached_process_name(pid):
    try:
        return psutil.Process(pid).name()
    except:return None

def clear_caches():
    global _window_cache, _cache_timestamp
    with _cache_lock:
        _window_cache.clear()
        _cache_timestamp = 0
    with _icon_cache_lock:
        _icon_cache.clear()
    _cached_process_name.cache_clear()

def get_active_process_name():
    if hwnd := user32.GetForegroundWindow():
        try:
            return psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1]).name()
        except:pass
    return None

def clean_window_title(title, exe_name, pid=None, max_length=40):
    if not title:
        return title
    exe_base = exe_name.lower().replace('.exe', '').strip()
    if exe_base == "msedge":
        title = "Microsoft Edge"
    elif exe_base == "explorer":
        title = re.sub(r'\s*-\s*File Explorer$', '', title, flags=re.IGNORECASE)
        if '\\' in title or '/' in title:
            parts = [p for p in title.replace('/', '\\').split('\\') if p]
            title = '\\'.join(parts[-2:]) if len(parts) >= 2 else (parts[0] if parts else title.strip())
        else:
            title = title.strip()
    elif exe_base in {"cmd", "powershell", "pwsh", "windowsterminal"}:
        if pid:
            try:
                if cwd := psutil.Process(pid).cwd():
                    title = os.path.basename(cwd.rstrip("\\/")) or cwd
            except:pass
        if not title:
            title = {"cmd": "Command Prompt", "powershell": "PowerShell",
                     "pwsh": "PowerShell", "windowsterminal": "Terminal"}.get(exe_base, "Terminal")
    else:
        for sep in [' - ', ' — ', ' – ', ' | ']:
            if sep in title:
                parts = [p.strip() for p in title.split(sep)]
                if parts and exe_base in parts[-1].lower():
                    parts = parts[:-1]
                title = sep.join(parts)
        title = re.sub(r'^\s*[-:|—–]\s*|\s*[-:|—–]\s*$', '', title).strip()
    if len(title) > max_length:
        title = title[:max_length].rstrip() + "…"
    return title

def simulate_alt_press():
    """Simulate Alt key press"""
    user32.keybd_event(0x12, 0, 0, 0)  # Alt down

def simulate_alt_release():
    """Simulate Alt key release"""
    user32.keybd_event(0x12, 0, 0x0002, 0)  # Alt up

class IVirtualDesktopManager(comtypes.IUnknown):
    _iid_ = IID_IVDM
    _methods_ = [comtypes.STDMETHOD(HRESULT, "IsWindowOnCurrentVirtualDesktop", [wintypes.HWND, POINTER(wintypes.BOOL)])]

class VirtualDesktopManager:
    def __init__(self):
        self.vdm = comtypes.client.CreateObject(CLSID_VDM, interface=IVirtualDesktopManager)
    def is_on_current_desktop(self, hwnd):
        is_on_current = wintypes.BOOL()
        return self.vdm.IsWindowOnCurrentVirtualDesktop(hwnd, comtypes.byref(is_on_current)) == 0 and is_on_current.value

def is_real_window(hwnd):
    if not (win32gui.GetParent(hwnd) == 0 and 
            not (win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOOLWINDOW) and
            win32gui.GetWindowText(hwnd).strip()):
        return False
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if process_name := _cached_process_name(pid):
            window_title = win32gui.GetWindowText(hwnd)
            for hidden_entry in PERMANENTLY_HIDDEN_WINDOWS:
                if '|' in hidden_entry:
                    hidden_process, hidden_title = hidden_entry.split('|', 1)
                    if process_name.lower() == hidden_process.lower():
                        if hidden_title == '*' or window_title.lower() == hidden_title.lower():
                            return False
    except:pass
    return True

def get_windows(filter_process=None):
    global _window_cache, _cache_timestamp
    current_time = time.time()
    with _cache_lock:
        if current_time - _cache_timestamp < _CACHE_DURATION and _window_cache:
            windows = _window_cache[:]
        else:
            vdm, windows = VirtualDesktopManager(), []
            try:
                all_windows = gw.getAllWindows()
            except:
                all_windows = []
            for w in all_windows:
                try:
                    if not is_real_window(w._hWnd) or not vdm.is_on_current_desktop(w._hWnd):
                        continue
                    _, pid = win32process.GetWindowThreadProcessId(w._hWnd)
                    if not (exe_name := _cached_process_name(pid)):
                        continue
                    try:
                        if config_manager.is_window_hidden(w.title, exe_name):
                            continue
                    except:pass
                    w.clean_title = clean_window_title(w.title, exe_name, pid)
                    windows.append(w)
                except:continue
            _window_cache, _cache_timestamp = windows[:], current_time
    return [w for w in windows if _cached_process_name(win32process.GetWindowThreadProcessId(w._hWnd)[1]).lower() == filter_process.lower()] if filter_process else windows

def get_window_icon_cached(hwnd, size=48):
    cache_key = (hwnd, size)
    with _icon_cache_lock:
        if cache_key in _icon_cache:
            return _icon_cache[cache_key]
    
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        process_name = _cached_process_name(pid)
        window_title = win32gui.GetWindowText(hwnd)

        is_settings = (process_name and process_name.lower() == "applicationframehost.exe" and "settings" in window_title.lower())
        
        if is_settings:
            windows_dir = os.environ.get('SystemRoot', 'C:\\Windows') 
            settings_icon_dir = os.path.join(windows_dir, 'ImmersiveControlPanel', 'images')
            
            pixmap = None
            for ext in ['logo.targetsize-48.png']:
                icon_path = os.path.join(settings_icon_dir, ext)
                if os.path.exists(icon_path):
                    pixmap = QtGui.QPixmap(icon_path)
                    if not pixmap.isNull():
                        pixmap = pixmap.scaled(size, size, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
                    if pixmap and not pixmap.isNull():
                        break
            with _icon_cache_lock:
                _icon_cache[cache_key] = pixmap
            return pixmap
    except Exception as e:
        print(f"Error checking for SystemSettings: {e}")
    
    hicon = (win32gui.SendMessage(hwnd, win32con.WM_GETICON, win32con.ICON_BIG, 0) or 
             win32gui.GetClassLong(hwnd, win32con.GCL_HICON) or 
             win32gui.SendMessage(hwnd, win32con.WM_GETICON, 2, 0) or 
             win32gui.SendMessage(hwnd, win32con.WM_GETICON, win32con.ICON_SMALL, 0) or 
             win32gui.GetClassLong(hwnd, win32con.GCL_HICONSM))
    pixmap = None
    if hicon:
        try:
            ico_x, ico_y = win32api.GetSystemMetrics(win32con.SM_CXICON), win32api.GetSystemMetrics(win32con.SM_CYICON)
            hdc, hbmp = win32ui.CreateDCFromHandle(win32gui.GetDC(0)), win32ui.CreateBitmap()
            hbmp.CreateCompatibleBitmap(hdc, ico_x, ico_y)
            hdc_mem = hdc.CreateCompatibleDC()
            hdc_mem.SelectObject(hbmp)
            win32gui.DrawIconEx(hdc_mem.GetSafeHdc(), 0, 0, hicon, ico_x, ico_y, 0, None, win32con.DI_NORMAL)
            bmpinfo = hbmp.GetInfo()
            image = QtGui.QImage(hbmp.GetBitmapBits(True), bmpinfo['bmWidth'], bmpinfo['bmHeight'], QtGui.QImage.Format_ARGB32)
            pixmap = QtGui.QPixmap.fromImage(image).scaled(size, size, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        except:pass
    with _icon_cache_lock:
        _icon_cache[cache_key] = pixmap
        if len(_icon_cache) > 200:
            for key in list(_icon_cache.keys())[:50]:
                del _icon_cache[key]
    return pixmap

def get_next_visible_window(exclude_hwnd=None, exclude_process=None):
    def enum_callback(hwnd, windows):
        if (hwnd == exclude_hwnd or not win32gui.IsWindowVisible(hwnd) or not win32gui.IsWindowEnabled(hwnd) or not win32gui.GetWindowText(hwnd) or
            win32gui.GetClassName(hwnd) in ['Progman', 'WorkerW', 'Shell_TrayWnd', 'Windows.UI.Core.CoreWindow', 'ApplicationFrameWindow', 'IME', 'MSCTFIME UI']):
            return True
        if exclude_process:
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                process_handle = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION | win32con.PROCESS_VM_READ, False, pid)
                exe_name = win32process.GetModuleFileNameEx(process_handle, 0)
                win32api.CloseHandle(process_handle)
                if exclude_process.lower() in exe_name.lower():
                    return True
            except:pass
        try:
            if win32gui.GetWindowPlacement(hwnd)[1] == win32con.SW_SHOWMINIMIZED:
                return True
            rect = win32gui.GetWindowRect(hwnd)
            if rect[2] - rect[0] < 50 or rect[3] - rect[1] < 50:
                return True
        except:return True
        windows.append(hwnd)
        return True
    windows = []
    try:
        win32gui.EnumWindows(enum_callback, windows)
    except:pass
    return windows[0] if windows else None

def activate_window(hwnd):
    if not hwnd:
        return False
    try:
        if win32gui.GetWindowPlacement(hwnd)[1] == win32con.SW_SHOWMINIMIZED:
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            time.sleep(0.05)
        try:
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        except:pass
        try:
            current_thread, target_thread = win32api.GetCurrentThreadId(), win32process.GetWindowThreadProcessId(hwnd)[0]
            if target_thread != current_thread:
                win32process.AttachThreadInput(current_thread, target_thread, True)
                win32gui.SetFocus(hwnd)
                win32gui.SetActiveWindow(hwnd)
                win32gui.SetForegroundWindow(hwnd)
                win32process.AttachThreadInput(current_thread, target_thread, False)
        except:pass
        try:
            if win32gui.GetForegroundWindow() != hwnd:
                win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                time.sleep(0.02)
                win32gui.BringWindowToTop(hwnd)
                win32gui.SetForegroundWindow(hwnd)
        except:pass
        return True
    except Exception as e:
        print(f"Error activating window: {e}")
        return False

class ConfigurationManager:
    def __init__(self):
        self.config_dir = os.path.dirname(sys.executable if getattr(sys, 'frozen', False) else os.path.abspath(__file__))
        self.config_file = os.path.join(self.config_dir, "config.json")
        self.config = self.load_config()
    
    def _get_default_config(self):
        return {"show_list_hotkey": "alt+tab", "enable_middle_mouse": True, "enable_ahk": True, "direct_apps": [], "ui_scale": 100, 
                "multi_process_close_all": True, "hidden_processes": [], "custom_shortcuts": [], "close_window_key": "space", 
                "close_all_mode_key": "shift", "target_all_key": "alt", "quit_program_key": "ctrl+e", "open_config_key": "ctrl+c",
                "blocked_apps": [], "hidden_windows": [], "hide_window_trigger": "enter", "double_tap_target_all": False,
                "always_hide_with_main_hotkey": False, "show_help_tooltip": True}

    def load_config(self):
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, 'r') as f:
                    default = self._get_default_config()
                    loaded_config = json.load(f)
                    default.update(loaded_config)
                    if "blocked_apps" in default and isinstance(default["blocked_apps"], list):
                        default["blocked_apps"] = [app for app in default["blocked_apps"] 
                                                   if isinstance(app, dict) and app.get("process_name")]
                    if "hidden_windows" in default and not isinstance(default["hidden_windows"], list):
                        default["hidden_windows"] = []
                    return default
            except:pass
        config = self._get_default_config()
        self.save_config(config)
        return config
    
    def save_config(self, config=None):
        try:
            with open(self.config_file, 'w') as f:
                json.dump(config or self.config, f, indent=4)
        except Exception as e:
            print(f"Error saving config: {e}")
    
    def _manage_list_item(self, key, action, index=None, **kwargs):
        """Generic list item management"""
        if key not in self.config:
            self.config[key] = []
        if action == 'add':
            self.config[key].append(kwargs)
        elif action == 'update' and 0 <= index < len(self.config[key]):
            self.config[key][index] = kwargs
        elif action == 'remove' and 0 <= index < len(self.config[key]):
            self.config[key].pop(index)
        self.save_config()
        if key in ['hidden_windows', 'blocked_apps']:
            clear_caches()
    
    def add_direct_app(self, name, hotkey, path, process_name):
        self._manage_list_item("direct_apps", 'add', name=name, hotkey=hotkey, path=path, process_name=process_name)
    
    def update_direct_app(self, index, name, hotkey, path, process_name):
        self._manage_list_item("direct_apps", 'update', index, name=name, hotkey=hotkey, path=path, process_name=process_name)
    
    def remove_direct_app(self, index):
        self._manage_list_item("direct_apps", 'remove', index)
    
    def get_direct_apps(self):
        return self.config.get("direct_apps", [])
    
    def get_blocked_apps(self):
        blocked_apps = self.config.get("blocked_apps", [])
        if not isinstance(blocked_apps, list):
            self.config["blocked_apps"] = []
            self.save_config()
            return []
        valid_apps = [app for app in blocked_apps if isinstance(app, dict) and app.get("process_name")]
        if len(valid_apps) != len(blocked_apps):
            self.config["blocked_apps"] = valid_apps
            self.save_config()
        return valid_apps
    
    def get_blocked_process_names(self):
        return [app.get('process_name', '') for app in self.get_blocked_apps() if app.get('process_name')]
    
    def add_blocked_window(self, name, process_name):
        self._manage_list_item("blocked_apps", 'add', name=name, process_name=process_name)
    
    def update_blocked_window(self, index, name, process_name):
        self._manage_list_item("blocked_apps", 'update', index, name=name, process_name=process_name)
    
    def remove_blocked_window(self, index):
        self._manage_list_item("blocked_apps", 'remove', index)
    
    def is_window_blocked(self, window_title, process_name):
        try:
            blocked_apps = self.config.get("blocked_apps", [])
            if not blocked_apps or not isinstance(blocked_apps, list):
                return False
            for blocked in blocked_apps:
                if not isinstance(blocked, dict):
                    continue
                if blocked.get("process_name", "").lower() == process_name.lower():
                    return True
            return False
        except:return False
    
    def get_shortcuts(self):
        return self.config.get("custom_shortcuts", []) or DEFAULT_SHORTCUTS
    
    def add_hidden_window(self, window_title, process_name):
        if "hidden_windows" not in self.config:
            self.config["hidden_windows"] = []
        if (hidden_key := f"{process_name}|{window_title}").lower() not in [h.lower() for h in self.config["hidden_windows"]]:
            self.config["hidden_windows"].append(hidden_key)
            self.save_config()
            clear_caches()

    def remove_hidden_window(self, index):
        self._manage_list_item("hidden_windows", 'remove', index)

    def get_hidden_windows(self):
        return self.config.get("hidden_windows", [])

    def is_window_hidden(self, window_title, process_name):
        window_key = f"{process_name}|{window_title}".lower()
        return window_key in [h.lower() for h in self.config.get("hidden_windows", [])]

config_manager = ConfigurationManager()

class AHKHotkeyManager:
    def __init__(self):
        self.ahk, self.hotkeys = (AHK() if AHK_AVAILABLE else None), {}
        if not self.ahk and AHK_AVAILABLE:
            try:
                self.ahk = AHK()
            except Exception as e:
                print(f"Could not initialize AHK: {e}")
    
    def register_hotkey(self, hotkey_string, callback, app_name=""):
        if not self.ahk:
            return False
        try:
            if hotkey_string in self.hotkeys:
                try:
                    old_ahk_format = self.hotkeys[hotkey_string]['ahk_format']
                    self.ahk.remove_hotkey(old_ahk_format)
                except:pass
            
            ahk_format = self.convert_to_ahk_format(hotkey_string)
            self.hotkeys[hotkey_string] = {'ahk_format': ahk_format, 'callback': callback, 'name': app_name}
            self.ahk.add_hotkey(ahk_format, callback)
            return True
        except Exception as e:
            print(f"Error registering AHK hotkey {hotkey_string}: {e}")
            return False
    
    def convert_to_ahk_format(self, hotkey_string):
        modifiers = {'ctrl': '^', 'control': '^', 'alt': '!', 'shift': '+', 'win': '#', 'windows': '#'}
        ahk_string, key = "", ""
        for part in hotkey_string.lower().split('+'):
            if (part := part.strip()) in modifiers:
                ahk_string += modifiers[part]
            else:
                key = part
        return ahk_string + (key.upper() if key.startswith('f') and key[1:].isdigit() else key)
    
    def start(self):
        if self.ahk and self.hotkeys:
            try:
                self.ahk.start_hotkeys()
                return True
            except Exception as e:
                print(f"Error starting AHK listener: {e}")
        return False
    
    def stop(self):
        if self.ahk:
            try:
                self.ahk.stop_hotkeys()
            except:pass
            time.sleep(0.05)
            self.hotkeys.clear()
            
ahk_manager = AHKHotkeyManager()

def force_selector_to_foreground(app):
    if not app.selector:
        return
    try:
        selector_hwnd = int(app.selector.winId())
        win32gui.SetWindowPos(selector_hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW)
        win32gui.BringWindowToTop(selector_hwnd)
        try:
            current_thread = win32api.GetCurrentThreadId()
            if foreground_hwnd := win32gui.GetForegroundWindow():
                if (foreground_thread := win32process.GetWindowThreadProcessId(foreground_hwnd)[0]) != current_thread:
                    win32process.AttachThreadInput(current_thread, foreground_thread, True)
            win32gui.SetForegroundWindow(selector_hwnd)
            win32gui.SetActiveWindow(selector_hwnd)
            win32gui.SetFocus(selector_hwnd)
            if foreground_hwnd and foreground_thread != current_thread:
                win32process.AttachThreadInput(current_thread, foreground_thread, False)
        except:pass
        app.selector.raise_()
        app.selector.activateWindow()
        app.selector.setFocus()
        QtCore.QTimer.singleShot(100, lambda: win32gui.SetWindowPos(selector_hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW))
    except:pass

def handle_single_window_invisible(app, window):
    if app.selector:
        app.selector.setWindowOpacity(0.0)
    try:
        hwnd = window._hWnd
        if win32gui.GetWindowPlacement(hwnd)[1] == win32con.SW_SHOWMINIMIZED:
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            time.sleep(0.05)
        try:
            current_thread, target_thread = win32api.GetCurrentThreadId(), win32process.GetWindowThreadProcessId(hwnd)[0]
            if target_thread != current_thread:
                win32process.AttachThreadInput(current_thread, target_thread, True)
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetActiveWindow(hwnd)
            win32gui.SetForegroundWindow(hwnd)
            if target_thread != current_thread:
                win32process.AttachThreadInput(current_thread, target_thread, False)
        except:
            try:
                win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
                win32gui.BringWindowToTop(hwnd)
                win32gui.SetForegroundWindow(hwnd)
            except:
                try:
                    user32.keybd_event(0x12, 0, 0, 0)
                    win32gui.SetForegroundWindow(hwnd)
                    user32.keybd_event(0x12, 0, 0x0002, 0)
                except:
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                    time.sleep(0.02)
                    win32gui.ShowWindow(hwnd, win32con.SW_SHOWNORMAL)
                    win32gui.BringWindowToTop(hwnd)
                    try:
                        win32gui.SetForegroundWindow(hwnd)
                    except:pass
        if app.selector:
            QtCore.QTimer.singleShot(185, app.selector.close)
    except:
        if app.selector:
            app.selector.close()

def launch_or_switch_app(app, app_config):
    if app.selector and app.selector.isVisible() and hasattr(app, 'selector_app_config') and app.selector_app_config and app.selector_app_config["process_name"] == app_config["process_name"]:
        if hasattr(app.selector, 'focus_check_timer'):
            app.selector.focus_check_timer.stop()
        app.selector.close()
        app.selector = app.selector_app_config = None
        return
    
    if app.selector:
        if hasattr(app.selector, 'focus_check_timer'):
            app.selector.focus_check_timer.stop()
        app.selector.close()
        app.selector = None
    
    app.selector_app_config = None
    
    app_windows = get_windows(filter_process=app_config["process_name"])
    if len(app_windows) == 1:
        try:
            active_hwnd = win32gui.GetForegroundWindow()
        except:
            active_hwnd = None
        if active_hwnd and app_windows and app_windows[0]._hWnd == active_hwnd:
            try:
                if next_hwnd := get_next_visible_window(exclude_hwnd=active_hwnd, exclude_process=app_config["process_name"]):
                    win32gui.SetWindowPos(active_hwnd, win32con.HWND_BOTTOM, 0, 0, 0, 0, win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE)
                    time.sleep(0.08)
                    activate_window(next_hwnd)
                return
            except:return
        app.show_app_selector_signal.emit(app_config)
        QtCore.QTimer.singleShot(10, lambda: handle_single_window_invisible(app, app_windows[0]))
    elif len(app_windows) == 2:
        try:
            current_hwnd = win32gui.GetForegroundWindow()
        except:
            current_hwnd = None
        current_is_app, other_window = False, None
        for window in app_windows:
            if window._hWnd == current_hwnd:
                current_is_app = True
            else:
                other_window = window
        if current_is_app and other_window:
            activate_window(other_window._hWnd)
        else:
            app.show_app_selector_signal.emit(app_config)
    elif len(app_windows) > 1:
        app.show_app_selector_signal.emit(app_config)
        QtCore.QTimer.singleShot(50, lambda: force_selector_to_foreground(app))
    else:
        try:
            subprocess.Popen([app_config["path"]], shell=False)
        except Exception as e:
            print(f"Failed to launch {app_config['name']}: {e}")
            
class IconLoader(QtCore.QThread):
    icons_loaded = QtCore.pyqtSignal(dict)
    def __init__(self, windows, scale):
        super().__init__()
        self.windows, self.scale = windows, scale
    def run(self):
        self.icons_loaded.emit({idx: pixmap for idx, window in enumerate(self.windows) if (pixmap := get_window_icon_cached(window._hWnd, size=int(52 * self.scale)))})

class WindowSelector(QtWidgets.QWidget):
    def __init__(self, windows, parent=None):
        super().__init__(parent)
        self.windows = windows[:]
        self.shortcut_map = {}
        self.row_widgets = []
        self.qshortcuts = []  
        
        self.close_window_key_pressed = False
        self.close_all_mode_key_pressed = False
        self.switching_window = False
        self.hide_trigger_held = False
        
        self.temp_protected_windows = set()
        self.close_all_mode_active = False
        self.close_all_target_processes = set()
        
        self.shortcut_keys = config_manager.get_shortcuts()
        self.multi_process_mode = config_manager.config.get("multi_process_close_all", True)
        self.key_name_to_code = self._build_key_mapping()
        
        self.double_tap_enabled = config_manager.config.get("double_tap_target_all", False)
        self.last_close_all_tap_time = 0
        self.double_tap_threshold = 0.4
        
        self.used_shortcuts = set()
        
        cfg = config_manager.config
        self.close_window_combo = self._parse_key_combo(cfg.get("close_window_key", "space"))
        self.close_all_mode_combo = self._parse_key_combo(cfg.get("close_all_mode_key", "shift"))
        self.target_all_combo = self._parse_key_combo(cfg.get("target_all_key", "alt"))
        self.quit_combo = self._parse_key_combo(cfg.get("quit_program_key", "ctrl+e"))
        self.config_combo = self._parse_key_combo(cfg.get("open_config_key", "ctrl+c"))
        self.hide_trigger_combo = self._parse_key_combo(cfg.get("hide_window_trigger", "enter"))
        self.shortcut_requires_modifiers = {s: (s.split('+')[-1], s.split('+')[:-1]) for s in self.shortcut_keys if '+' in s}
        
        screen = QtWidgets.QApplication.primaryScreen()
        dpi, screen_geom = screen.logicalDotsPerInch(), screen.geometry()
        base_scale = dpi / 200.0 * (1.3 if screen_geom.width() <= 2560 else 1.0)
        self.scale = base_scale * (cfg.get("ui_scale", 100) / 100.0)
        
        self.setWindowFlags(QtCore.Qt.FramelessWindowHint | QtCore.Qt.WindowStaysOnTopHint | QtCore.Qt.Tool)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground, False)
        self.setStyleSheet("background-color: #000000; border-radius: 10px;")
        
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        
        pad = int(15 * self.scale)
        self.layout = QtWidgets.QVBoxLayout(self)
        self.layout.setContentsMargins(pad, pad, pad, pad)
        self.layout.setSpacing(int(6 * self.scale))
        
        self.tooltip_widget = None
        if cfg.get("show_help_tooltip", True):
            self.tooltip_widget = self._create_help_tooltip()
            self.layout.addWidget(self.tooltip_widget)
            self.layout.addSpacing(int(10 * self.scale))
        
        self._prebuild_shortcut_map()
        
        self._register_qshortcuts()
        
        self.focus_check_timer = QtCore.QTimer(self)
        self.focus_check_timer.timeout.connect(self.check_if_still_focused)
        self.focus_check_timer.start(500)
        
        self.side_button_listener = None
        self.alt_is_pressed = False
        self._setup_side_button_listener()
        
        self.init_ui_fast()
        
        self.icon_loader = IconLoader(self.windows, self.scale)
        self.icon_loader.icons_loaded.connect(self.update_icons)
        self.icon_loader.start()
    
    def _setup_side_button_listener(self):
        """Setup mouse listener for side button (back button) as Alt"""
        def on_mouse_event(x, y, button, pressed):
            if button == mouse.Button.x1:  # Side button (back)
                if pressed and not self.alt_is_pressed:
                    self.alt_is_pressed = True
                    simulate_alt_press()
                elif not pressed and self.alt_is_pressed:
                    self.alt_is_pressed = False
                    simulate_alt_release()
        
        try:
            self.side_button_listener = mouse.Listener(on_click=on_mouse_event)
            self.side_button_listener.daemon = True
            self.side_button_listener.start()
            print("Side button listener started")
        except Exception as e:
            print(f"Failed to setup side button listener: {e}")
    
    def _cleanup_side_button_listener(self):
        """Cleanup side button listener and release Alt if pressed"""
        if self.alt_is_pressed:
            simulate_alt_release()
            self.alt_is_pressed = False
        
        if self.side_button_listener:
            try:
                self.side_button_listener.stop()
                self.side_button_listener.join(timeout=0.5)
                self.side_button_listener = None
                print("Side button listener stopped")
            except Exception as e:
                print(f"Error stopping side button listener: {e}")
    
    def _create_help_tooltip(self):
        """Create a help bar widget showing keyboard shortcuts"""
        tooltip = QtWidgets.QWidget()
        tooltip.setStyleSheet(f"""
            QWidget {{
                background-color: rgba(0, 30, 50, 200);
                border-radius: 5px;
                border: 1px solid rgba(100, 150, 200, 100);
            }}
        """)
        
        layout = QtWidgets.QHBoxLayout(tooltip)
        layout.setContentsMargins(int(10 * self.scale), int(8 * self.scale), 
                                  int(10 * self.scale), int(8 * self.scale))
        layout.setSpacing(int(20 * self.scale))
        
        cfg = config_manager.config
        config_key = cfg.get("open_config_key", "ctrl+c")
        quit_key = cfg.get("quit_program_key", "ctrl+e")
        
        shortcuts = [
            ("Settings", config_key.lower()),
            ("Quit", quit_key.lower())
        ]
        
        for idx, (label_text, shortcut_text) in enumerate(shortcuts):
            if idx > 0:
                separator = QtWidgets.QLabel("•")
                separator.setFont(QtGui.QFont("Segoe UI", int(10 * self.scale)))
                separator.setStyleSheet("color: #666666; background: transparent; border: none;")
                layout.addWidget(separator)
            
            label = QtWidgets.QLabel(label_text)
            label.setFont(QtGui.QFont("Segoe UI", int(10 * self.scale)))
            label.setStyleSheet("color: #cccccc; background: transparent; border: none;")
            layout.addWidget(label)
            
            shortcut_label = QtWidgets.QLabel(shortcut_text)
            shortcut_label.setFont(QtGui.QFont("Consolas", int(9 * self.scale), QtGui.QFont.Bold))
            shortcut_label.setStyleSheet(f"""
                color: #ffffff;
                background-color: rgba(70, 130, 180, 150);
                padding: {int(3 * self.scale)}px {int(6 * self.scale)}px;
                border-radius: 3px;
                border: none;
            """)
            layout.addWidget(shortcut_label)
        
        layout.addStretch()
        
        tooltip.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        
        return tooltip
    
    def _prebuild_shortcut_map(self):
        """Build shortcut map immediately before UI rendering for instant shortcut response"""
        for idx, window in enumerate(self.windows):
            if idx < len(self.shortcut_keys):
                shortcut = self.shortcut_keys[idx]
                self.shortcut_map[shortcut] = (window, None)
    
    def _register_qshortcuts(self):
        """Register Qt shortcuts for immediate keyboard response (faster than keyPressEvent)"""
        for idx, window in enumerate(self.windows):
            if idx >= len(self.shortcut_keys):
                break
            
            shortcut_key = self.shortcut_keys[idx]
            
            try:
                if shortcut_key == 'tab':
                    key_sequence = QtGui.QKeySequence(QtCore.Qt.Key_Tab)
                elif '+' in shortcut_key:
                    parts = shortcut_key.split('+')
                    key_text = parts[-1].upper()
                    
                    mod_map = {'ctrl': 'Ctrl', 'alt': 'Alt', 'shift': 'Shift', 'meta': 'Meta', 'win': 'Meta'}
                    mods = [mod_map.get(p.lower(), p.capitalize()) for p in parts[:-1]]
                    
                    if key_text.startswith('F') and key_text[1:].isdigit():
                        key_text = key_text.upper()
                    
                    seq_string = '+'.join(mods + [key_text])
                    key_sequence = QtGui.QKeySequence(seq_string)
                else:
                    key_sequence = QtGui.QKeySequence(shortcut_key.upper())
                
                if not key_sequence.isEmpty():
                    qt_shortcut = QtWidgets.QShortcut(key_sequence, self)
                    qt_shortcut.setContext(QtCore.Qt.WidgetWithChildrenShortcut)
                    
                    qt_shortcut.activated.connect(
                        lambda sk=shortcut_key: self._handle_qshortcut_activated(sk)
                    )
                    
                    self.qshortcuts.append(qt_shortcut)
            except Exception as e:
                print(f"Failed to register QShortcut for '{shortcut_key}': {e}")
                continue
    
    def _handle_qshortcut_activated(self, shortcut_key):
        """Handle QShortcut activation - called BEFORE keyPressEvent for faster response"""
        if shortcut_key not in self.shortcut_map:
            return
        
        window, _ = self.shortcut_map[shortcut_key]
        
        if self.hide_trigger_held:
            try:
                _, pid = win32process.GetWindowThreadProcessId(window._hWnd)
                if process_name := _cached_process_name(pid):
                    config_manager.add_hidden_window(window.title, process_name)
                    self.windows = [w for w in self.windows if w._hWnd != window._hWnd]
                    (self.close if not self.windows else lambda: self._remove_closed_windows_from_ui([window]))()
            except:pass
            return
        
        if self.close_all_mode_key_pressed:
            if not self.close_all_mode_active:
                self.activate_close_all_mode(window)
            else:
                try:
                    _, pid = win32process.GetWindowThreadProcessId(window._hWnd)
                    if process_name := _cached_process_name(pid):
                        if (is_new := process_name.lower() not in [p.lower() for p in self.close_all_target_processes]) and self.multi_process_mode:
                            self.activate_close_all_mode(window)
                        else:
                            self.toggle_temp_protection(window)
                except:
                    pass
        elif self.close_window_key_pressed:
            if shortcut_key not in self.used_shortcuts:
                self.used_shortcuts.add(shortcut_key)
                self.close_single_window(window)
        else:
            self.switch_window(window)
    
    def showEvent(self, event):
        """Called when window is shown - grab keyboard immediately"""
        super().showEvent(event)
        self.grabKeyboard()
        self.setFocus()
        self.raise_()
        self.activateWindow()
    
    def _parse_key_combo(self, combo_string):
        """Parse key combo string, returning None if disabled"""
        if not combo_string or combo_string.strip().lower() in ('null', 'none', ''):
            return None
        parts = [p.strip().lower() for p in combo_string.split('+')]
        return (parts[:-1], parts[-1]) if len(parts) > 1 else ([], parts[0])
    
    def _check_key_combo(self, combo, event_key, qt_modifiers):
        """Check if key combo matches, returns False if combo is None (disabled)"""
        if combo is None:
            return False
        required_mods, required_key = combo
        if not all(mod in self._get_current_modifiers_string(qt_modifiers) for mod in required_mods):
            return False
        if required_key in self.key_name_to_code:
            return self.key_name_to_code[required_key] == event_key
        return False
    
    def _build_key_mapping(self):
        mapping = {}
        for attr_name in dir(QtCore.Qt):
            if attr_name.startswith('Key_'):
                key_value = getattr(QtCore.Qt, attr_name)
                key_name = attr_name[4:].lower()
                mapping[key_name] = key_value
        
        for alias, original in {'esc': 'escape', 'ctrl': 'control', 'caps': 'capslock', 'enter': 'return', 'win': 'meta'}.items():
            if original in mapping:
                mapping[alias] = mapping[original]
        return mapping
    
    def _get_current_modifiers_string(self, qt_modifiers):
        mods = []
        if qt_modifiers & QtCore.Qt.ControlModifier:
            mods.append('ctrl')
        if qt_modifiers & QtCore.Qt.AltModifier:
            mods.append('alt')
        if qt_modifiers & QtCore.Qt.ShiftModifier:
            mods.append('shift')
        return mods
    
    def _find_matching_shortcut(self, event_key, key_text, modifiers):
        """Find shortcut that matches the given key and modifiers"""
        current_mods = self._get_current_modifiers_string(modifiers)
        for shortcut in sorted(self.shortcut_map.keys(), key=lambda s: '+' not in s):
            if '+' in shortcut:
                parts = shortcut.split('+')
                required_key = parts[-1]
                required_mods = parts[:-1]
                if not all(mod in current_mods for mod in required_mods):
                    continue
                if (key_text and required_key == key_text) or \
                   (required_key in self.key_name_to_code and self.key_name_to_code[required_key] == event_key):
                    return shortcut
            else:
                if (key_text and shortcut == key_text and not current_mods) or \
                   (shortcut in self.key_name_to_code and self.key_name_to_code[shortcut] == event_key and not current_mods):
                    return shortcut
        return None
    
    def check_if_still_focused(self):
        if not self.switching_window:
            try:
                if win32gui.GetForegroundWindow() not in (int(self.winId()), 0):
                    self.focus_check_timer.stop()
                    self.release_all_modifier_keys()
                    self.close()
            except:pass
    
    def release_all_modifier_keys(self):
        for vk in [0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5]:
            try:
                user32.keybd_event(vk, 0, 0x0002, 0)
            except:pass
        self.close_window_key_pressed = self.close_all_mode_key_pressed = self.hide_trigger_held = False
    
    def closeEvent(self, event):
        if hasattr(self, 'focus_check_timer'):
            self.focus_check_timer.stop()
        self._cleanup_side_button_listener()
        self.release_all_modifier_keys()
        self.releaseKeyboard()
        super().closeEvent(event)
    
    def handle_row_click(self, event, window):
        (self.close_single_window if event.button() == QtCore.Qt.RightButton else self.switch_window)(window)
        event.accept()
    
    def _format_shortcut_display(self, shortcut):
        """Format shortcut for display with Unicode symbols"""
        if not shortcut:
            return ""
        
        modifier_symbols = {'ctrl': '⌃','alt': '⌥',}
        if '+' in shortcut:
            parts = shortcut.split('+')
            if len(parts) == 2 and parts[0].lower() == 'shift' and len(parts[1]) == 1 and parts[1].isalpha():
                return parts[1].upper()
            
            formatted_parts = []
            for i, part in enumerate(parts[:-1]):  
                part_lower = part.lower()
                formatted_parts.append(modifier_symbols.get(part_lower, part.upper()))
            
            last_part = parts[-1].lower()
            if last_part.startswith('f') and last_part[1:].isdigit():  
                formatted_parts.append(last_part.upper())
            elif len(last_part) == 1 and last_part.isalpha():  
                formatted_parts.append(last_part)
            else:  
                formatted_parts.append(last_part.upper())
            
            return ''.join(formatted_parts)  
        
        shortcut_lower = shortcut.lower()
        if shortcut_lower.startswith('f') and shortcut_lower[1:].isdigit():
            return shortcut.upper()
        return shortcut if (len(shortcut) == 1 and shortcut.isalpha()) else shortcut.upper()

    def init_ui_fast(self):
        scale, font = self.scale, QtGui.QFont("Segoe UI", int(12 * self.scale))
        self.row_widgets = []
        num_windows, num_columns = len(self.windows), (3 if len(self.windows) > 24 else (2 if len(self.windows) > 12 else 1))
        if num_columns > 1:
            columns_layout = QtWidgets.QHBoxLayout()
            base_per_column, extra, start_idx = num_windows // num_columns, num_windows % num_columns, 0
            for col_num in range(num_columns):
                items_in_column = base_per_column + (1 if col_num < extra else 0)
                column_layout = QtWidgets.QVBoxLayout()
                column_layout.setSpacing(int(6 * scale))
                self._build_column(column_layout, self.windows[start_idx:start_idx + items_in_column], start_idx, scale, font)
                columns_layout.addLayout(column_layout)
                if col_num < num_columns - 1:
                    columns_layout.addSpacing(int(20 * scale))
                start_idx += items_in_column
            self.layout.addLayout(columns_layout)
        else:
            self._build_column(self.layout, self.windows, 0, scale, font)
        self.layout.addStretch(1)
        self.adjustSize()
        self._scale_and_center()
    
    def _build_column(self, column_layout, windows, start_idx, scale, font):
        for idx, w in enumerate(windows):
            global_idx = start_idx + idx
            shortcut = self.shortcut_keys[global_idx] if global_idx < len(self.shortcut_keys) else None
            row = QtWidgets.QWidget()
            row_layout = QtWidgets.QHBoxLayout(row)
            row_layout.setContentsMargins(int(5 * scale), int(5 * scale), int(5 * scale), int(5 * scale))
            row_layout.setSpacing(int(10 * scale))
            row.setStyleSheet("QWidget {background-color: rgb(0, 17, 30); border-radius: 5px;}")
            row.window_ref = w
            row.mousePressEvent = lambda event, window=w: self.handle_row_click(event, window)
            row.setAttribute(QtCore.Qt.WA_Hover, True)
            
            # SIMPLIFIED SHORTCUT LABEL WITH FIXED WIDTHS BY CHARACTER COUNT
            formatted_shortcut = self._format_shortcut_display(shortcut)
            shortcut_label = QtWidgets.QLabel(formatted_shortcut)
            shortcut_label.setFont(QtGui.QFont("Segoe UI", int(14 * scale), QtGui.QFont.Bold))
            
            # Set width based on character count
            if shortcut:
                char_count = len(formatted_shortcut)
                if char_count == 1:
                    label_width = int(45 * scale)
                elif char_count == 2:
                    label_width = int(90 * scale)
                else:  # 3 or more characters
                    label_width = int(120 * scale)
            else:
                label_width = int(30 * scale)
            
            shortcut_label.setFixedWidth(label_width)
            shortcut_label.setAlignment(QtCore.Qt.AlignCenter)
            shortcut_label.setStyleSheet(f"color: #ffffff; background: transparent;")
            shortcut_label.setObjectName("shortcut_label")
            shortcut_label.mousePressEvent = lambda event, window=w: self.handle_row_click(event, window)
            shortcut_label.installEventFilter(self)  
            row_layout.addWidget(shortcut_label)
            
            icon_size = int(52 * scale)
            icon_label = QtWidgets.QLabel()
            icon_label.setFixedSize(icon_size, icon_size)
            icon_label.setStyleSheet("background-color: #333333; border-radius: 4px;")
            icon_label.setObjectName(f"icon_label_{global_idx}")
            icon_label.mousePressEvent = lambda event, window=w: self.handle_row_click(event, window)
            icon_label.installEventFilter(self) 
            row_layout.addWidget(icon_label)
            
            title_layout = QtWidgets.QHBoxLayout()
            title_layout.setSpacing(int(6 * scale))
            title_layout.setContentsMargins(0, 0, 0, 0)
            protection_indicator = QtWidgets.QLabel("●")
            protection_indicator.setStyleSheet(f"color: #ff4444; font-size: {int(24 * scale)}px; background: transparent;")
            protection_indicator.setObjectName(f"protection_indicator_{global_idx}")
            protection_indicator.setVisible(False)
            protection_indicator.installEventFilter(self)  
            title_layout.addWidget(protection_indicator)
            btn = QtWidgets.QPushButton(getattr(w, 'clean_title', w.title))
            btn.setFont(font)
            btn.setStyleSheet(f"QPushButton {{color: #ffffff; background: transparent; border: none; padding: {int(8 * scale)}px {int(12 * scale)}px; text-align: left;}}")
            btn.clicked.connect(lambda checked, win=w: self.switch_window(win))
            btn.installEventFilter(self)  
            title_layout.addWidget(btn, 1)
            title_widget = QtWidgets.QWidget()
            title_widget.setLayout(title_layout)
            title_widget.setStyleSheet("background: transparent;")
            title_widget.installEventFilter(self)  
            row_layout.addWidget(title_widget, 1)
            column_layout.addWidget(row)
            self.row_widgets.append((row, global_idx))
            
            if shortcut:
                if shortcut in self.shortcut_map:
                    window_ref, _ = self.shortcut_map[shortcut]
                    self.shortcut_map[shortcut] = (window_ref, row)
                else:
                    self.shortcut_map[shortcut] = (w, row)
            
            if len(self.windows) <= 12 and (global_idx + 1) % 4 == 0 and (global_idx + 1) != len(self.windows):
                column_layout.addItem(QtWidgets.QSpacerItem(20, int(25 * scale), QtWidgets.QSizePolicy.Minimum, QtWidgets.QSizePolicy.Fixed))
                        
    def update_icons(self, icons_dict):
        for row, global_idx in self.row_widgets:
            if global_idx in icons_dict and icons_dict[global_idx]:
                if icon_label := row.findChild(QtWidgets.QLabel, f"icon_label_{global_idx}"):
                    icon_label.setPixmap(icons_dict[global_idx])
                    icon_label.setStyleSheet("")
    
    def _scale_and_center(self):
        screen = QtWidgets.QApplication.primaryScreen().geometry()
        width_ratio, height_ratio = (0.7, 0.85) if screen.width() <= 1920 else ((0.55, 0.75) if screen.width() <= 2560 else (0.45, 0.7))
        content_size = self.sizeHint()
        self.resize(min(content_size.width(), int(screen.width() * width_ratio)), min(content_size.height(), int(screen.height() * height_ratio)))
        size = self.frameGeometry()
        self.move((screen.width() - size.width()) // 2, (screen.height() - size.height()) // 2)
    
    def toggle_temp_protection(self, window):
        try:
            _, pid = win32process.GetWindowThreadProcessId(window._hWnd)
            if not (process_name := _cached_process_name(pid)) or process_name.lower() not in [p.lower() for p in self.close_all_target_processes]:
                return
        except:return
        (self.temp_protected_windows.remove if window._hWnd in self.temp_protected_windows else self.temp_protected_windows.add)(window._hWnd)
        self._update_protection_indicator(window._hWnd)
        self._check_and_cancel_if_all_protected()
    
    def _update_protection_indicator(self, hwnd):
        for row, global_idx in self.row_widgets:
            if hasattr(row, 'window_ref') and row.window_ref._hWnd == hwnd:
                if indicator := row.findChild(QtWidgets.QLabel, f"protection_indicator_{global_idx}"):
                    if self.close_all_mode_active:
                        try:
                            _, pid = win32process.GetWindowThreadProcessId(hwnd)
                            if process_name := _cached_process_name(pid):
                                indicator.setVisible(process_name.lower() in [p.lower() for p in self.close_all_target_processes] and hwnd not in self.temp_protected_windows)
                            else:
                                indicator.setVisible(False)
                        except:
                            indicator.setVisible(False)
                    else:
                        indicator.setVisible(False)
                break
    
    def activate_close_all_mode(self, window):
        try:
            _, pid = win32process.GetWindowThreadProcessId(window._hWnd)
            if not (process_name := _cached_process_name(pid)):
                return False
            if self.close_all_mode_active and self.multi_process_mode:
                if process_name.lower() not in [p.lower() for p in self.close_all_target_processes]:
                    self.close_all_target_processes.add(process_name)
                for w in self.windows:
                    self._update_protection_indicator(w._hWnd)
                self._check_and_cancel_if_all_protected()
                return True
            self.close_all_mode_active = True
            self.close_all_target_processes = {process_name}
            self.temp_protected_windows.clear()
            for w in self.windows:
                self._update_protection_indicator(w._hWnd)
            self._check_and_cancel_if_all_protected()
            return True
        except:return False
    
    def _check_and_cancel_if_all_protected(self):
        """Check if all target windows are protected and cancel close-all mode if so"""
        if self.close_all_mode_active:
            target_windows = [w for w in self.windows if (lambda: (process_name := _cached_process_name(win32process.GetWindowThreadProcessId(w._hWnd)[1])) and 
                                                                  process_name.lower() in [p.lower() for p in self.close_all_target_processes] if True else False)()]
            if target_windows and all(w._hWnd in self.temp_protected_windows for w in target_windows):
                self.cancel_close_all_mode()
    
    def execute_close_all(self):
            if not self.close_all_mode_active or not self.close_all_target_processes:
                return
            windows_to_close = [w for w in self.windows if (lambda: (process_name := _cached_process_name(win32process.GetWindowThreadProcessId(w._hWnd)[1])) and 
                                                                process_name.lower() in [p.lower() for p in self.close_all_target_processes] and 
                                                                w._hWnd not in self.temp_protected_windows if True else False)()]
            for w in windows_to_close:
                try:
                    win32gui.PostMessage(w._hWnd, win32con.WM_CLOSE, 0, 0)
                except:pass
            self.windows = [w for w in self.windows if w._hWnd not in [x._hWnd for x in windows_to_close]]
            self.temp_protected_windows.clear()
            self.close_all_mode_active = False
            self.close_all_target_processes.clear()
            self.close_all_mode_key_pressed = False 
            if hasattr(self, 'used_shortcuts'):
                self.used_shortcuts.clear()
            (self.close if not self.windows else lambda: (self._remove_closed_windows_from_ui(windows_to_close)))()
    
    def cancel_close_all_mode(self):
        if self.close_all_mode_active:
            self.close_all_mode_active = False
            self.close_all_target_processes.clear()
            self.temp_protected_windows.clear()
            self.close_all_mode_key_pressed = False
            if hasattr(self, 'used_shortcuts'):
                self.used_shortcuts.clear()
            for row, global_idx in self.row_widgets:
                if indicator := row.findChild(QtWidgets.QLabel, f"protection_indicator_{global_idx}"):
                    indicator.setVisible(False)
                
    def target_all_applications(self):
        if not self.close_all_mode_active:
            return
        all_processes = {_cached_process_name(win32process.GetWindowThreadProcessId(w._hWnd)[1]) for w in self.windows if (lambda: True)()}
        all_processes = {p for p in all_processes if p}
        if all_processes - {p.lower() for p in self.close_all_target_processes}:
            self.close_all_target_processes.update(all_processes)
            for w in self.windows:
                self._update_protection_indicator(w._hWnd)
            self._check_and_cancel_if_all_protected()
    
    def switch_window(self, window):
        try:
            self.switching_window = True
            if hasattr(self, 'focus_check_timer'):
                self.focus_check_timer.stop()
            activate_window(window._hWnd)
            QtCore.QTimer.singleShot(150, self.close)
        except Exception as e:
            print(f"Error switching to window: {e}")
            self.close()
    
    def close_single_window(self, window):
        try:
            win32gui.PostMessage(window._hWnd, win32con.WM_CLOSE, 0, 0)
            self.windows = [w for w in self.windows if w._hWnd != window._hWnd]
            (self.close if not self.windows else lambda: self._remove_closed_windows_from_ui([window]))()
        except:pass
    
    def _remove_closed_windows_from_ui(self, closed_windows):
        closed_hwnds = {w._hWnd for w in closed_windows}
        self.windows = [w for w in self.windows if w._hWnd not in closed_hwnds]
        
        def stop_timers(layout):
            if layout is not None:
                for i in range(layout.count()):
                    item = layout.itemAt(i)
                    widget = item.widget()
                    if widget is not None and hasattr(widget, '_unhighlight_timer'):
                        widget._unhighlight_timer.stop()
                    elif item.layout():
                        stop_timers(item.layout())
        
        stop_timers(self.layout)
        
        tooltip_ref = self.tooltip_widget
        tooltip_spacing = None
        
        def clear_layout(layout):
            if layout is not None:
                while layout.count():
                    item = layout.takeAt(0)
                    widget = item.widget()
                    if widget is not None:
                        if widget == tooltip_ref:
                            continue
                        widget.setParent(None)
                        widget.deleteLater()
                    elif item.layout():
                        clear_layout(item.layout())
        
        clear_layout(self.layout)
        
        if tooltip_ref is not None:
            self.layout.addWidget(tooltip_ref)
            self.layout.addSpacing(int(10 * self.scale))
        
        self.shortcut_map.clear()
        self.row_widgets = []
        
        scale = self.scale
        font = QtGui.QFont("Segoe UI", int(12 * scale))
        num_windows = len(self.windows)
        num_columns = (3 if num_windows > 24 else (2 if num_windows > 12 else 1))
        
        if num_columns > 1:
            columns_layout = QtWidgets.QHBoxLayout()
            base_per_column = num_windows // num_columns
            extra = num_windows % num_columns
            start_idx = 0
            
            for col_num in range(num_columns):
                items_in_column = base_per_column + (1 if col_num < extra else 0)
                column_layout = QtWidgets.QVBoxLayout()
                column_layout.setSpacing(int(6 * scale))
                self._build_column(column_layout, self.windows[start_idx:start_idx + items_in_column], start_idx, scale, font)
                columns_layout.addLayout(column_layout)
                if col_num < num_columns - 1:
                    columns_layout.addSpacing(int(20 * scale))
                start_idx += items_in_column
            
            self.layout.addLayout(columns_layout)
        else:
            self._build_column(self.layout, self.windows, 0, scale, font)
        
        self.layout.addStretch(1)
        
        if hasattr(self, 'icon_loader'):
            self.icon_loader.wait()   
        self.icon_loader = IconLoader(self.windows, self.scale)
        self.icon_loader.icons_loaded.connect(self.update_icons)
        self.icon_loader.start()
        
        self.layout.activate()
        QtWidgets.QApplication.processEvents()
        self.adjustSize()
        QtCore.QTimer.singleShot(10, self._scale_and_center)
    
    def _rebuild_shortcuts(self):
        self.shortcut_map.clear()
        def collect(layout):
            rows = []
            for i in range(layout.count()):
                if (item := layout.itemAt(i)).widget() and hasattr(item.widget(), 'window_ref'):
                    rows.append(item.widget())
                elif item.layout():
                    rows.extend(collect(item.layout()))
            return rows
        for idx, row_widget in enumerate(collect(self.layout)):
            if idx < len(self.shortcut_keys):
                shortcut = self.shortcut_keys[idx]
                if shortcut_label := row_widget.findChild(QtWidgets.QLabel, "shortcut_label"):
                    shortcut_label.setText(self._format_shortcut_display(shortcut))
                self.shortcut_map[shortcut] = (row_widget.window_ref, row_widget)
    
    def event(self, event):
        if event.type() == QtCore.QEvent.KeyPress:
            if event.key() == QtCore.Qt.Key_Tab:
                self.keyPressEvent(event)
                return True  
        return super().event(event)

    def keyPressEvent(self, event):
        if event.isAutoRepeat():
            event.ignore()
            return
        
        modifiers = event.modifiers()
        key_text = event.text().lower()
        event_key = event.key()
        
        if event_key == QtCore.Qt.Key_Tab:
            key_text = 'tab'
        
        if self.hide_trigger_combo and self._check_key_combo(self.hide_trigger_combo, event_key, modifiers):
            self.hide_trigger_held = True
            event.accept()
            return
        
        if self.hide_trigger_held:
            if matched_shortcut := self._find_matching_shortcut(event_key, key_text, modifiers):
                try:
                    window, _ = self.shortcut_map[matched_shortcut]
                    _, pid = win32process.GetWindowThreadProcessId(window._hWnd)
                    if process_name := _cached_process_name(pid):
                        config_manager.add_hidden_window(window.title, process_name)
                        self.windows = [w for w in self.windows if w._hWnd != window._hWnd]
                        (self.close if not self.windows else lambda: self._remove_closed_windows_from_ui([window]))()
                except:pass
                event.accept()
                return
        
        if self.target_all_combo and self.close_all_mode_key_pressed and self._check_key_combo(self.target_all_combo, event_key, modifiers):
            try:
                if hasattr(self, "shortcut_map") and self.shortcut_map:
                    if window := next(iter(self.shortcut_map.values()))[0]:
                        self.activate_close_all_mode(window)
                else:
                    self.close_all_mode_active = True
                self.target_all_applications()
            except:pass
            event.accept()
            return
        
        if self.config_combo and self._check_key_combo(self.config_combo, event_key, modifiers):
            self.hide()
            ConfigDialog().exec_()
            event.accept()
            return
        
        if self.quit_combo and self._check_key_combo(self.quit_combo, event_key, modifiers):
            self.release_all_modifier_keys()
            event.accept()
            QtCore.QTimer.singleShot(50, lambda: QtWidgets.QApplication.quit())
            return
        
        if self.close_all_mode_combo and self._check_key_combo(self.close_all_mode_combo, event_key, modifiers):
            if self.close_all_mode_active:
                self.cancel_close_all_mode()
            else:
                if self.double_tap_enabled:
                    current_time = time.time()
                    if current_time - self.last_close_all_tap_time < self.double_tap_threshold:
                        self.close_all_mode_key_pressed = True
                        try:
                            if hasattr(self, "shortcut_map") and self.shortcut_map:
                                if window := next(iter(self.shortcut_map.values()))[0]:
                                    self.activate_close_all_mode(window)
                            else:
                                self.close_all_mode_active = True
                            self.target_all_applications()
                        except:pass
                        self.last_close_all_tap_time = 0  
                    else:
                        self.close_all_mode_key_pressed = True
                        self.last_close_all_tap_time = current_time
                else:
                    self.close_all_mode_key_pressed = True
            event.accept()
            return
        
        if self.close_window_combo and self._check_key_combo(self.close_window_combo, event_key, modifiers):
            if self.close_all_mode_active:
                self.execute_close_all()
            else:
                self.cancel_close_all_mode()
                self.close_window_key_pressed = True
            event.accept()
            return
        
        if matched_shortcut := self._find_matching_shortcut(event_key, key_text, modifiers):
            pass
        else:
            super().keyPressEvent(event)
    
    def keyReleaseEvent(self, event):
        if event.isAutoRepeat():
            event.ignore()
            return
        
        modifiers = event.modifiers()
        event_key = event.key()
        key_text = event.text().lower()
        
        if self.hide_trigger_combo and self._check_key_combo(self.hide_trigger_combo, event_key, modifiers):
            self.hide_trigger_held = False
        
        if self.close_window_combo and self._check_key_combo(self.close_window_combo, event_key, modifiers):
            self.close_window_key_pressed = False
            self.used_shortcuts.clear()
        
        if matched_shortcut := self._find_matching_shortcut(event_key, key_text, modifiers):
            self.used_shortcuts.discard(matched_shortcut)
        
        event.accept()
    
    def eventFilter(self, obj, event):
        """Handle hover events on child widgets to highlight parent row"""
        if event.type() == QtCore.QEvent.Enter:
            parent = obj.parent()
            while parent and not hasattr(parent, 'window_ref'):
                parent = parent.parent()
            if parent and hasattr(parent, 'window_ref'):
                if hasattr(parent, '_unhighlight_timer'):
                    parent._unhighlight_timer.stop()
                parent.setStyleSheet("background-color: #2a2a2a; border-radius: 5px;")
        elif event.type() == QtCore.QEvent.Leave:
            parent = obj.parent()
            while parent and not hasattr(parent, 'window_ref'):
                parent = parent.parent()
            if parent and hasattr(parent, 'window_ref'):
                if not hasattr(parent, '_unhighlight_timer'):
                    parent._unhighlight_timer = QtCore.QTimer()
                    parent._unhighlight_timer.setSingleShot(True)
                    parent._unhighlight_timer.timeout.connect(
                        lambda p=parent: p.setStyleSheet("background-color: rgb(0, 17, 30); border-radius: 5px;") if not p.underMouse() else None
                    )
                parent._unhighlight_timer.start(50)  
        return super().eventFilter(obj, event)
    
def create_line_edit(placeholder=""):
    le = QtWidgets.QLineEdit()
    if placeholder:
        le.setPlaceholderText(placeholder)
    return le

def create_info_button(parent, info_text):
    info_btn = QtWidgets.QToolButton()
    info_icon = parent.style().standardIcon(QtWidgets.QStyle.SP_MessageBoxQuestion)
    info_btn.setIcon(info_icon)
    info_btn.setIconSize(QtCore.QSize(32, 32))
    info_btn.setFixedSize(44, 44)
    info_btn.setStyleSheet("border: none;")
    info_btn.clicked.connect(lambda: (msg := QtWidgets.QMessageBox(parent), 
                                      msg.setWindowTitle("Info"), 
                                      msg.setText(info_text), 
                                      msg.setIcon(QtWidgets.QMessageBox.NoIcon),
                                      msg.setWindowIcon(info_icon),
                                      msg.exec_()))
    return info_btn

def create_info_field_row(parent, label_text, widget, info_text):
    """Create a row with info button, label, and widget"""
    row = QtWidgets.QHBoxLayout()
    row.addWidget(create_info_button(parent, info_text))
    row.addWidget(QtWidgets.QLabel(label_text))
    row.addWidget(widget)
    return row

class ConfigDialog(QtWidgets.QDialog):
    config_changed = QtCore.pyqtSignal()
    
    def __init__(self, parent=None):
        super().__init__(parent)
        
        screen = QtWidgets.QApplication.primaryScreen()
        dpi = screen.logicalDotsPerInch()
        screen_geom = screen.geometry()
        
        base_scale = dpi / 96.0  
        
        if screen_geom.width() <= 1920:
            self.scale = base_scale * 0.85
        elif screen_geom.width() <= 2560:
            self.scale = base_scale * 0.75
        else:
            self.scale = base_scale * 0.65
        
        self.scale = max(0.7, min(1.2, self.scale))
        
        self.setWindowTitle("Window Switcher Settings")
        self.setModal(True)
        
        screen_width = screen_geom.width()
        screen_height = screen_geom.height()
        
        window_width = screen_width // 2
        window_height = int(screen_height * 0.85)
        
        self.setMinimumSize(window_width, window_height)
        self.resize(window_width, window_height)
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.WindowStaysOnTopHint)
        
        font_size = int(9 * self.scale)
        checkbox_size = int(font_size * 2.0)  
        self.setStyleSheet(f"""
            QWidget {{ 
                font-size: {font_size}pt; 
                font-weight: normal;
            }}
            QCheckBox::indicator {{
                width: {checkbox_size}px;
                height: {checkbox_size}px;
            }}
            QGroupBox {{
                font-weight: normal;
            }}
        """)
        
        self.init_ui()
        self.load_current_config()
    
    def init_ui(self):
        """Initialize UI with scaled components"""
        main_layout = QtWidgets.QVBoxLayout(self)
        
        title_label = QtWidgets.QLabel("Window Switcher Settings")
        title_font = title_label.font()
        title_font.setPointSize(int(12 * self.scale))
        title_font.setBold(True)
        title_font.setWeight(QtGui.QFont.Bold)
        title_label.setFont(title_font)
        main_layout.addWidget(title_label)
        
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll_content = QtWidgets.QWidget()
        scroll.setWidget(scroll_content)
        content_layout = QtWidgets.QVBoxLayout(scroll_content)
        
        section_spacing = int(10 * self.scale)
        content_layout.setSpacing(section_spacing)
        
        info_texts = {
            "hotkey": "The keyboard shortcut that opens the main window selector list. Default is Alt+Tab.",
            "always_hide": "When enabled, pressing the window list hotkey will always close any open list (main or direct app). When disabled, it will switch from a direct app list to the main list.",
            "shortcuts": "Custom keys for selecting windows in the list. Use space or comma to separate. Leave empty for defaults (a, s, d, f, etc.). Supports combinations like 'alt+s', 'shift+a' (shown as 'A'), or F-keys like 'f1', 'ctrl+f2'.",
            "close_window": "Press this and the displayed shortcut key to close it. Set to 'null' to disable.",
            "close_all_mode": "1.Press this button to turn the Close-All Mode ON or OFF.\n\n2. Press a shortcut to mark all windows of that application for closing.\n\n3. Press shortcuts to unmark one or more windows.\n\n4. Confirm closing with Close Window button.\n\nSet to 'null' to disable.",
            "target_all": "When in Close-All Mode, press this key to mark all applications for closing at once. Set to 'null' to disable.",
            "hide_trigger": "Hold this key and press a window shortcut to hide that window from the selector list. You can unhide windows using the 'Manage Hidden Windows' button. Set to 'null' to disable.",
            "quit_program": "Press this key combination while the list is visible to quit the application, can also be done in trayicon. Set to 'null' to disable.",
            "open_config": "Press this key combination while the list is visible to open the settings dialog, can also be done in trayicon. Set to 'null' to disable.",
            "scale": "Adjust the size of the window selector interface. Range from 50% to 150% of default size.",
            "ahk": "Enable AutoHotKey integration for deeper customization. Requires AHK to be installed.",
            "middle_mouse": "Enable opening the window selector by clicking the middle mouse button. you may need to disable middle mouse in other programs",
            "multi_process": "In Close-All Mode, allow marking windows from multiple different applications simultaneously. does not prevent target all ",
            "double_tap": "Double-tap the Close-All Mode key quickly to automatically target all applications without pressing the Target All key.",
            "hidden_windows": "Shows the list of hidden windows and gives you the option to unhide them",
            "blocked_windows": "Manage windows where the list should not appear over (useful for videogames).",
            "direct_apps": "Create keyboard shortcuts to directly launch or switch to apps or without showing the list.\n\nexeptions:\nif there are multiple windows of the same aplicaton this shows a list of only those windows\n\nor if you are in one of tow windows for the same application. instantly jump betwean them"
        }
        
        self.show_list_hotkey_field = self._create_line_edit("e.g., alt+tab")
        self.always_hide_checkbox = QtWidgets.QCheckBox("Always hide with window list hotkey")
        
        hotkey_row = QtWidgets.QHBoxLayout()
        hotkey_row.addWidget(self._create_info_button(info_texts["hotkey"]))
        hotkey_row.addWidget(QtWidgets.QLabel("Hotkey:"))
        hotkey_row.addWidget(self.show_list_hotkey_field)
        
        always_hide_row = QtWidgets.QHBoxLayout()
        always_hide_row.addWidget(self._create_info_button(info_texts["always_hide"]))
        always_hide_row.addWidget(self.always_hide_checkbox)
        always_hide_row.addStretch()
        
        hotkey_group = QtWidgets.QGroupBox("Window List Hotkey")
        hotkey_group_layout = QtWidgets.QVBoxLayout()
        hotkey_group_layout.addLayout(hotkey_row)
        hotkey_group_layout.addLayout(always_hide_row)
        hotkey_group.setLayout(hotkey_group_layout)
        content_layout.addWidget(hotkey_group)
        
        self.shortcuts_field = self._create_line_edit("e.g., a s d f alt+s f1 f2 ctrl+f3 (space/comma-separated, empty for defaults)")
        shortcuts_group = QtWidgets.QGroupBox("Custom Shortcut Keys")
        shortcuts_layout = QtWidgets.QHBoxLayout()
        shortcuts_layout.addWidget(self._create_info_button(info_texts["shortcuts"]))
        shortcuts_layout.addWidget(self.shortcuts_field, 1)
        shortcuts_group.setLayout(shortcuts_layout)
        content_layout.addWidget(shortcuts_group)
        
        self.close_window_key_field = self._create_line_edit("e.g., space or 'null' to disable")
        self.close_all_mode_key_field = self._create_line_edit("e.g., shift or 'null' to disable")
        self.target_all_key_field = self._create_line_edit("e.g., alt or 'null' to disable")
        self.hide_window_trigger_field = self._create_line_edit("e.g., enter or 'null' to disable")
        
        group_box_layout = QtWidgets.QVBoxLayout()
        fields = {
            "Close Window:": (self.close_window_key_field, info_texts["close_window"]),
            "Close-All Mode:": (self.close_all_mode_key_field, info_texts["close_all_mode"]),
            "Target All Apps:": (self.target_all_key_field, info_texts["target_all"]),
            "Hide Trigger Key:": (self.hide_window_trigger_field, info_texts["hide_trigger"])
        }
        for label_text, (widget, info_text) in fields.items():
            group_box_layout.addLayout(self._create_info_field_row(label_text, widget, info_text))
        
        group_box = QtWidgets.QGroupBox("Action Modifier Keys")
        group_box.setLayout(group_box_layout)
        
        self.quit_program_key_field = self._create_line_edit("e.g., ctrl+e or 'null' to disable")
        self.open_config_key_field = self._create_line_edit("e.g., ctrl+c or 'null' to disable")
        
        program_keys_layout = QtWidgets.QVBoxLayout()
        program_fields = {
            "Quit Program:": (self.quit_program_key_field, info_texts["quit_program"]),
            "Open Config:": (self.open_config_key_field, info_texts["open_config"])
        }
        for label_text, (widget, info_text) in program_fields.items():
            program_keys_layout.addLayout(self._create_info_field_row(label_text, widget, info_text))
        
        program_group = QtWidgets.QGroupBox("Program Control Keys")
        program_group.setLayout(program_keys_layout)
        
        keys_row = QtWidgets.QHBoxLayout()
        keys_row.addWidget(group_box)
        keys_row.addWidget(program_group)
        content_layout.addLayout(keys_row)
        
        options_row = QtWidgets.QHBoxLayout()
        
        self.scale_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.scale_slider.setMinimum(5)
        self.scale_slider.setMaximum(15)
        self.scale_label = QtWidgets.QLabel("100%")
        self.scale_slider.valueChanged.connect(lambda v: self.scale_label.setText(f"{v * 10}%"))
        
        scale_layout = QtWidgets.QHBoxLayout()
        scale_layout.addWidget(self._create_info_button(info_texts["scale"]))
        scale_layout.addWidget(QtWidgets.QLabel("50%"))
        scale_layout.addWidget(self.scale_slider, 1)
        scale_layout.addWidget(QtWidgets.QLabel("150%"))
        scale_layout.addWidget(self.scale_label)
        
        scale_group = QtWidgets.QGroupBox("Interface Scale")
        scale_group.setLayout(scale_layout)
        
        self.ahk_checkbox = QtWidgets.QCheckBox("Enable AHK Integration")
        self.middle_mouse_checkbox = QtWidgets.QCheckBox("Enable Middle Mouse Button")
        self.multi_process_checkbox = QtWidgets.QCheckBox("Allow targeting multiple processes")
        self.double_tap_checkbox = QtWidgets.QCheckBox("Double-tap to Target All")
        self.show_tooltip_checkbox = QtWidgets.QCheckBox("Show help tooltip")
        
        left_options = QtWidgets.QVBoxLayout()
        left_options.addWidget(scale_group)
        
        ahk_layout = QtWidgets.QHBoxLayout()
        ahk_layout.addWidget(self._create_info_button(info_texts["ahk"]))
        ahk_layout.addWidget(self.ahk_checkbox)
        ahk_layout.addStretch()
        ahk_group = QtWidgets.QGroupBox("Hotkey System")
        ahk_group.setLayout(ahk_layout)
        left_options.addWidget(ahk_group)
        
        options_row.addLayout(left_options, 1)
        
        right_options = QtWidgets.QVBoxLayout()
        
        mouse_layout = QtWidgets.QHBoxLayout()
        mouse_layout.addWidget(self._create_info_button(info_texts["middle_mouse"]))
        mouse_layout.addWidget(self.middle_mouse_checkbox)
        mouse_layout.addStretch()
        mouse_group = QtWidgets.QGroupBox("Mouse Options")
        mouse_group.setLayout(mouse_layout)
        right_options.addWidget(mouse_group)
        
        tooltip_layout = QtWidgets.QHBoxLayout()
        tooltip_layout.addWidget(self._create_info_button("Shows keyboard shortcuts on the left side of the window list."))
        tooltip_layout.addWidget(self.show_tooltip_checkbox)
        tooltip_layout.addStretch()
        tooltip_group = QtWidgets.QGroupBox("Display Options")
        tooltip_group.setLayout(tooltip_layout)
        right_options.addWidget(tooltip_group)
        
        multi_layout = QtWidgets.QVBoxLayout()
        multi_row1 = QtWidgets.QHBoxLayout()
        multi_row1.addWidget(self._create_info_button(info_texts["multi_process"]))
        multi_row1.addWidget(self.multi_process_checkbox)
        multi_row1.addStretch()
        multi_layout.addLayout(multi_row1)
        
        multi_row2 = QtWidgets.QHBoxLayout()
        multi_row2.addWidget(self._create_info_button(info_texts["double_tap"]))
        multi_row2.addWidget(self.double_tap_checkbox)
        multi_row2.addStretch()
        multi_layout.addLayout(multi_row2)
        
        multi_group = QtWidgets.QGroupBox("Close-All Mode")
        multi_group.setLayout(multi_layout)
        right_options.addWidget(multi_group)
        
        options_row.addLayout(right_options, 1)
        content_layout.addLayout(options_row)
        
        bottom_row = QtWidgets.QHBoxLayout()
        for title, info_key, btn_text, callback in [
            ("Hidden Windows", "hidden_windows", "Manage Hidden Windows...", self.open_hidden_windows_manager),
            ("Blocked Windows", "blocked_windows", "Manage Blocked Windows...", self.open_blocked_windows_manager),
            ("Direct App Shortcuts", "direct_apps", "Manage Direct App Shortcuts...", self.open_direct_apps_manager)
        ]:
            group = QtWidgets.QGroupBox(title)
            layout = QtWidgets.QVBoxLayout()
            btn_row = QtWidgets.QHBoxLayout()
            btn_row.addWidget(self._create_info_button(info_texts[info_key]))
            btn = self._create_button(btn_text)
            btn.clicked.connect(callback)
            btn_row.addWidget(btn)
            layout.addLayout(btn_row)
            group.setLayout(layout)
            bottom_row.addWidget(group)
        
        content_layout.addLayout(bottom_row)
        main_layout.addWidget(scroll)
        
        btn_layout = QtWidgets.QHBoxLayout()
        btn_layout.addStretch()
        for label, callback in [("Save", self.save_config), ("Cancel", self.reject)]:
            btn = self._create_button(label)
            btn.clicked.connect(callback)
            btn_layout.addWidget(btn)
        main_layout.addLayout(btn_layout)
    
    def _create_line_edit(self, placeholder=""):
        """Create a scaled line edit"""
        le = QtWidgets.QLineEdit()
        if placeholder:
            le.setPlaceholderText(placeholder)
        le.setMinimumHeight(int(24 * self.scale))
        return le
    
    def _create_button(self, text):
        """Create a scaled button"""
        btn = QtWidgets.QPushButton(text)
        btn.setAutoDefault(False)
        btn.setDefault(False)
        btn.setMinimumHeight(int(28 * self.scale))
        return btn
    
    def _create_info_button(self, info_text):
        """Create a scaled info button"""
        info_btn = QtWidgets.QToolButton()
        info_icon = self.style().standardIcon(QtWidgets.QStyle.SP_MessageBoxQuestion)
        info_btn.setIcon(info_icon)
        
        font_size = int(9 * self.scale)
        icon_size = int(font_size * 1.8)  
        button_size = int(font_size * 2.4)  
        
        info_btn.setIconSize(QtCore.QSize(icon_size, icon_size))
        info_btn.setFixedSize(button_size, button_size)
        info_btn.setStyleSheet("border: none;")
        info_btn.clicked.connect(lambda: self._show_info_dialog(info_text, info_icon))
        return info_btn
    
    def _show_info_dialog(self, info_text, icon):
        """Show scaled info dialog"""
        msg = QtWidgets.QMessageBox(self)
        msg.setWindowTitle("Info")
        msg.setText(info_text)
        msg.setIcon(QtWidgets.QMessageBox.NoIcon)
        msg.setWindowIcon(icon)
        msg.setStyleSheet(f"QLabel {{ font-size: {int(9 * self.scale)}pt; font-weight: normal; }}")
        msg.exec_()
    
    def _create_info_field_row(self, label_text, widget, info_text):
        """Create a row with info button, label, and widget"""
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self._create_info_button(info_text))
        row.addWidget(QtWidgets.QLabel(label_text))
        row.addWidget(widget)
        return row
    
    def load_current_config(self):
        """Load configuration into UI"""
        cfg = config_manager.config
        if custom_shortcuts := cfg.get("custom_shortcuts", []):
            display_shortcuts = []
            for s in custom_shortcuts:
                if s.startswith("shift+") and len(s) == 7 and s[6].isalpha():
                    display_shortcuts.append(s[6].upper())
                else:
                    display_shortcuts.append(s)
            self.shortcuts_field.setText(" ".join(display_shortcuts))
        
        self.close_window_key_field.setText(cfg.get("close_window_key", "space"))
        self.close_all_mode_key_field.setText(cfg.get("close_all_mode_key", "shift"))
        self.target_all_key_field.setText(cfg.get("target_all_key", "alt"))
        self.quit_program_key_field.setText(cfg.get("quit_program_key", "ctrl+e"))
        self.open_config_key_field.setText(cfg.get("open_config_key", "ctrl+c"))
        self.show_list_hotkey_field.setText(cfg.get("show_list_hotkey", "alt+tab"))
        self.always_hide_checkbox.setChecked(cfg.get("always_hide_with_main_hotkey", False))
        self.scale_slider.setValue(cfg.get("ui_scale", 100) // 10)
        self.ahk_checkbox.setChecked(cfg.get("enable_ahk", True))
        self.middle_mouse_checkbox.setChecked(cfg.get("enable_middle_mouse", True))
        self.multi_process_checkbox.setChecked(cfg.get("multi_process_close_all", True))
        self.double_tap_checkbox.setChecked(cfg.get("double_tap_target_all", False))
        self.show_tooltip_checkbox.setChecked(cfg.get("show_help_tooltip", True))
        self.hide_window_trigger_field.setText(cfg.get("hide_window_trigger", "enter"))
    
    def save_config(self):
        """Save configuration"""
        cfg = config_manager.config
        if shortcuts_text := self.shortcuts_field.text().strip():
            shortcuts = []
            for s in [s.strip() for s in re.split(r'[,\s]+', shortcuts_text) if s.strip()]:
                if len(s) == 1 and s.isupper() and s.isalpha():
                    shortcuts.append(f"shift+{s.lower()}")
                else:
                    shortcuts.append(s.lower())
            cfg["custom_shortcuts"] = shortcuts
        else:
            cfg["custom_shortcuts"] = []

        def normalize_key(value):
            if not value:
                return "null"
            value = value.strip().lower()
            return "null" if value in ('null', 'none', '') else value
        
        cfg.update({
            "close_window_key": normalize_key(self.close_window_key_field.text()),
            "close_all_mode_key": normalize_key(self.close_all_mode_key_field.text()),
            "target_all_key": normalize_key(self.target_all_key_field.text()),
            "quit_program_key": normalize_key(self.quit_program_key_field.text()),
            "open_config_key": normalize_key(self.open_config_key_field.text()),
            "show_list_hotkey": self.show_list_hotkey_field.text().strip(),
            "always_hide_with_main_hotkey": self.always_hide_checkbox.isChecked(),
            "ui_scale": self.scale_slider.value() * 10,
            "enable_ahk": self.ahk_checkbox.isChecked(),
            "enable_middle_mouse": self.middle_mouse_checkbox.isChecked(),
            "multi_process_close_all": self.multi_process_checkbox.isChecked(),
            "double_tap_target_all": self.double_tap_checkbox.isChecked(),
            "show_help_tooltip": self.show_tooltip_checkbox.isChecked(),
            "hide_window_trigger": normalize_key(self.hide_window_trigger_field.text())
        })
        config_manager.save_config()
        self.accept()
        QtCore.QTimer.singleShot(100, lambda: (self.config_changed.emit(), QtWidgets.QApplication.instance().reload_configuration() 
        if hasattr(QtWidgets.QApplication.instance(), 'reload_configuration') else None))
    
    def open_direct_apps_manager(self):
        if (app := QtWidgets.QApplication.instance()) and hasattr(app, 'show_direct_apps_manager'):
            self.hide()
            app.show_direct_apps_manager()
            self.show()
    
    def open_hidden_windows_manager(self):
        if (app := QtWidgets.QApplication.instance()) and hasattr(app, 'show_hidden_windows_manager'):
            self.hide()
            app.show_hidden_windows_manager()
            self.show()
    
    def open_blocked_windows_manager(self):
        if (app := QtWidgets.QApplication.instance()) and hasattr(app, 'show_blocked_windows_manager'):
            self.hide()
            app.show_blocked_windows_manager()
            self.show()
            
class BaseAppDialog(QtWidgets.QDialog):
    """Base dialog with automatic scaling"""
    def __init__(self, parent, title, min_width=650):
        super().__init__(parent)
        
        screen = QtWidgets.QApplication.primaryScreen()
        dpi = screen.logicalDotsPerInch()
        screen_geom = screen.geometry()
        
        base_scale = dpi / 96.0
        
        if screen_geom.width() <= 1920:
            self.scale = base_scale * 0.85
        elif screen_geom.width() <= 2560:
            self.scale = base_scale * 0.75
        else:
            self.scale = base_scale * 0.65
        
        self.scale = max(0.7, min(1.2, self.scale))
        
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(int(min_width * self.scale))
        self.setWindowFlags(QtCore.Qt.Dialog | QtCore.Qt.FramelessWindowHint | QtCore.Qt.WindowStaysOnTopHint)
        
        font_size = int(9 * self.scale)
        checkbox_size = int(font_size * 2.0)  
        self.setStyleSheet(f"""
            QWidget {{ 
                font-size: {font_size}pt; 
                font-weight: normal;
            }}
            QCheckBox::indicator {{
                width: {checkbox_size}px;
                height: {checkbox_size}px;
            }}
        """)
    

class ItemConfigDialog(BaseAppDialog):
    """Generic config dialog for Direct Apps and Blocked Windows"""
    def __init__(self, parent=None, item_type="direct_app", item_config=None, index=-1):
        self.item_type = item_type
        title = "Configure Direct App Shortcut" if item_type == "direct_app" else "Configure Blocked Window"
        super().__init__(parent, title)
        self.item_config, self.index = item_config, index
        self.setup_ui()
        if item_config:
            self.load_config(item_config)
    
    def _create_line_edit(self, placeholder=""):
        """Create a scaled line edit"""
        le = QtWidgets.QLineEdit()
        if placeholder:
            le.setPlaceholderText(placeholder)
        le.setMinimumHeight(int(24 * self.scale))
        return le
    
    def _create_button(self, text):
        """Create a scaled button"""
        btn = QtWidgets.QPushButton(text)
        btn.setAutoDefault(False)
        btn.setDefault(False)
        btn.setMinimumHeight(int(28 * self.scale))
        return btn
    
    def setup_ui(self):
        layout = QtWidgets.QVBoxLayout()
        
        title_label = QtWidgets.QLabel(f"{self.windowTitle()}")
        title_font = title_label.font()
        title_font.setPointSize(int(10 * self.scale))
        title_font.setBold(True)
        title_font.setWeight(QtGui.QFont.Bold)
        title_label.setFont(title_font)
        layout.addWidget(title_label)
        
        self.name_edit = self._create_line_edit("e.g., Chrome, VSCode" if self.item_type == "direct_app" else "e.g., Unwanted App")
        self.process_edit = self._create_line_edit("e.g., chrome.exe")
        
        form = QtWidgets.QFormLayout()
        form.setSpacing(int(8 * self.scale))
        form.addRow("App Name:" if self.item_type == "direct_app" else "Name:", self.name_edit)
        
        if self.item_type == "direct_app":
            self.hotkey_edit = self._create_line_edit("e.g., ctrl+alt+c")
            self.path_edit = self._create_line_edit("Path to executable")
            form.addRow("Hotkey:", self.hotkey_edit)
            
            path_layout = QtWidgets.QHBoxLayout()
            self.browse_btn = self._create_button("Browse...")
            self.browse_btn.clicked.connect(self.browse_path)
            path_layout.addWidget(self.path_edit, 1)
            path_layout.addWidget(self.browse_btn)
            form.addRow("App Path:", path_layout)
        
        form.addRow("Process Name:", self.process_edit)
        layout.addLayout(form)
        
        btn_layout = QtWidgets.QHBoxLayout()
        btn_layout.addStretch()
        for label, callback in [("Cancel", self.reject), ("Save", self.save)]:
            btn = self._create_button(label)
            btn.clicked.connect(callback)
            btn_layout.addWidget(btn)
        layout.addLayout(btn_layout)
        
        self.setLayout(layout)
    
    def browse_path(self):
        if file_path := QtWidgets.QFileDialog.getOpenFileName(self, "Select Application", "", "Executables (*.exe);;All Files (*.*)")[0]:
            self.path_edit.setText(file_path)
            if not self.process_edit.text():
                self.process_edit.setText(os.path.basename(file_path))
    
    def load_config(self, config):
        self.name_edit.setText(config.get("name", ""))
        self.process_edit.setText(config.get("process_name", ""))
        if self.item_type == "direct_app":
            self.hotkey_edit.setText(config.get("hotkey", ""))
            self.path_edit.setText(config.get("path", ""))
    
    def save(self):
        if not (name := self.name_edit.text().strip()):
            return QtWidgets.QMessageBox.warning(self, "Error", f"{'App name' if self.item_type == 'direct_app' else 'Name'} is required.")
        if self.item_type == "direct_app" and not (hotkey := self.hotkey_edit.text().strip()):
            return QtWidgets.QMessageBox.warning(self, "Error", "Hotkey is required.")
        if not (process_name := self.process_edit.text().strip()):
            return QtWidgets.QMessageBox.warning(self, "Error", "Process name is required.")
        
        self.result = {"name": name, "process_name": process_name}
        if self.item_type == "direct_app":
            self.result.update({"hotkey": hotkey, "path": self.path_edit.text().strip()})
        self.accept()
    
    def get_result(self):
        return getattr(self, 'result', None)

class BaseManagerDialog(BaseAppDialog):
    """Generic manager dialog for Direct Apps, Hidden Windows, and Blocked Windows"""
    def __init__(self, parent=None, manager_type="direct_apps"):
        self.manager_type = manager_type
        titles = {
            "direct_apps": "Manage Direct App Shortcuts",
            "hidden_windows": "Manage Hidden Windows",
            "blocked_apps": "Manage Blocked Windows"
        }
        super().__init__(parent, titles[manager_type], 850)
        self.parent_app = None
        self.setMinimumHeight(500)
        self.setup_ui()
        self.refresh_list()
    
    def setup_ui(self):
        layout = QtWidgets.QVBoxLayout()
        layout.addWidget(QtWidgets.QLabel(f"{self.windowTitle()}"))
        self.list_widget = QtWidgets.QListWidget()
        layout.addWidget(self.list_widget)
        btn_layout = QtWidgets.QHBoxLayout()
        btn_layout.addStretch()
        if self.manager_type == "hidden_windows":
            buttons = [("Unhide Selected", self.unhide_window), ("Close", self.accept)]
        else:
            buttons = [("Add New", self.add_item), ("Edit", self.edit_item), ("Delete", self.delete_item), ("Close", self.accept)]
        for label, callback in buttons:
            btn = QtWidgets.QPushButton(label)
            btn.setAutoDefault(False)
            btn.setDefault(False)
            btn.clicked.connect(callback)
            btn_layout.addWidget(btn)
        layout.addLayout(btn_layout)
        self.setLayout(layout)
    
    def refresh_list(self):
        self.list_widget.clear()
        if self.manager_type == "direct_apps":
            items = config_manager.get_direct_apps()
            if not items:
                self.list_widget.addItem("No direct app shortcuts configured.")
                return
            for i, app in enumerate(items):
                display = f"{app['name']}  |  {app['hotkey']}  |  {app['process_name']}"
                item = QtWidgets.QListWidgetItem(display)
                item.setData(QtCore.Qt.UserRole, i)
                self.list_widget.addItem(item)
        elif self.manager_type == "hidden_windows":
            items = config_manager.get_hidden_windows()
            if not items:
                self.list_widget.addItem("No hidden windows configured.")
                return
            for i, hidden_entry in enumerate(items):
                item = QtWidgets.QListWidgetItem(hidden_entry)
                item.setData(QtCore.Qt.UserRole, i)
                self.list_widget.addItem(item)
        else:
            items = config_manager.get_blocked_apps()
            if not items:
                self.list_widget.addItem("No blocked windows configured.")
                return
            for i, blocked in enumerate(items):
                display = f"{blocked['name']}  |  {blocked['process_name']}"
                item = QtWidgets.QListWidgetItem(display)
                item.setData(QtCore.Qt.UserRole, i)
                self.list_widget.addItem(item)
    
    def add_item(self):
        item_type = "direct_app" if self.manager_type == "direct_apps" else "blocked_window"
        dialog = ItemConfigDialog(None, item_type)
        if dialog.exec_() == QtWidgets.QDialog.Accepted and (result := dialog.get_result()):
            if self.manager_type == "direct_apps":
                config_manager.add_direct_app(result['name'], result['hotkey'], result['path'], result['process_name'])
            else:
                config_manager.add_blocked_window(result['name'], result['process_name'])
            self.refresh_list()
            if self.parent_app:
                self.parent_app.reload_configuration()
    
    def edit_item(self):
        if not (current_item := self.list_widget.currentItem()) or (index := current_item.data(QtCore.Qt.UserRole)) is None:
            return QtWidgets.QMessageBox.warning(self, "No Selection", "Please select an item.")
        items = config_manager.get_direct_apps() if self.manager_type == "direct_apps" else config_manager.get_blocked_apps()
        if 0 <= index < len(items):
            item_type = "direct_app" if self.manager_type == "direct_apps" else "blocked_window"
            dialog = ItemConfigDialog(None, item_type, items[index], index)
            if dialog.exec_() == QtWidgets.QDialog.Accepted and (result := dialog.get_result()):
                if self.manager_type == "direct_apps":
                    config_manager.update_direct_app(index, result['name'], result['hotkey'], result['path'], result['process_name'])
                else:
                    config_manager.update_blocked_window(index, result['name'], result['process_name'])
                self.refresh_list()
                if self.parent_app:
                    self.parent_app.reload_configuration()
    
    def delete_item(self):
        if not (current_item := self.list_widget.currentItem()) or (index := current_item.data(QtCore.Qt.UserRole)) is None:
            return QtWidgets.QMessageBox.warning(self, "No Selection", "Please select an item.")
        items = config_manager.get_direct_apps() if self.manager_type == "direct_apps" else config_manager.get_blocked_apps()
        if 0 <= index < len(items):
            item_name = items[index].get('name', 'Unknown')
            if QtWidgets.QMessageBox.question(self, "Confirm Delete", f"Delete '{item_name}'?", 
                                             QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No) == QtWidgets.QMessageBox.Yes:
                if self.manager_type == "direct_apps":
                    config_manager.remove_direct_app(index)
                else:
                    config_manager.remove_blocked_window(index)
                self.refresh_list()
                if self.parent_app:
                    self.parent_app.reload_configuration()
    
    def unhide_window(self):
        if not (current_item := self.list_widget.currentItem()) or (index := current_item.data(QtCore.Qt.UserRole)) is None:
            return QtWidgets.QMessageBox.warning(self, "No Selection", "Please select a window.")
        config_manager.remove_hidden_window(index)
        self.refresh_list()
        
class ReadyNotification(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(QtCore.Qt.FramelessWindowHint | QtCore.Qt.WindowStaysOnTopHint | QtCore.Qt.Tool)
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)
        
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(20, 15, 20, 15)
        
        container = QtWidgets.QWidget()
        container.setStyleSheet("""
            QWidget {
                background-color: #000000;
                border: 2px solid #0078d4;
                border-radius: 8px;}""")
        
        container_layout = QtWidgets.QHBoxLayout(container)
        container_layout.setContentsMargins(100, 50, 100, 50)
        icon_label = QtWidgets.QLabel("✓")
        icon_label.setStyleSheet("color: #4CAF50; font-size: 44px; font-weight: bold; background: transparent; border: none;")
        container_layout.addWidget(icon_label)
        text_label = QtWidgets.QLabel("Window Switcher Active")
        text_label.setStyleSheet("color: #ffffff; font-size: 24px; font-weight: bold; background: transparent; border: none;")
        container_layout.addWidget(text_label)
        
        layout.addWidget(container)
        
        screen = QtWidgets.QApplication.primaryScreen().geometry()
        self.adjustSize()
        self.move((screen.width() - self.width()) // 2, (screen.height() - self.height()) // 2)
        
        self.opacity_effect = QtWidgets.QGraphicsOpacityEffect()
        self.setGraphicsEffect(self.opacity_effect)
        
        self.fade_animation = QtCore.QPropertyAnimation(self.opacity_effect, b"opacity")
        self.fade_animation.setDuration(300)
        self.fade_animation.setStartValue(1.0)
        self.fade_animation.setEndValue(0.0)
        self.fade_animation.finished.connect(self.close)
        QtCore.QTimer.singleShot(1000, self.fade_animation.start)
        
class MainApp(QtWidgets.QApplication):
    show_selector_signal = QtCore.pyqtSignal()
    show_app_selector_signal = QtCore.pyqtSignal(dict)
    launch_direct_app_signal = QtCore.pyqtSignal(int)
    def __init__(self, argv):
        super().__init__(argv)
        self.selector = self.current_selector_app = self.selector_app_config = None
        self.window_order, self.tray_icon = [], None
        for sig, slot in [(self.show_selector_signal, self.toggle_selector), (self.show_app_selector_signal, self.show_app_selector), 
                          (self.launch_direct_app_signal, self.handle_direct_app_launch)]:
            sig.connect(slot, QtCore.Qt.QueuedConnection)
        self.setup_tray_icon()
    
    def quit(self):
        try:
            keyboard.unhook_all()
        except:pass
        ahk_manager.stop()
        global _mouse_listener, _side_button_listener
        
        if _mouse_listener:
            try:
                _mouse_listener.stop()
                _mouse_listener.join(timeout=0.5)
            except Exception as e:
                print(f"Error stopping mouse listener during quit: {e}")
            finally:
                _mouse_listener = None
        
        if _side_button_listener:
            try:
                _side_button_listener.stop()
                _side_button_listener.join(timeout=0.5)
            except Exception as e:
                print(f"Error stopping side button listener during quit: {e}")
            finally:
                _side_button_listener = None
        
        for vk in [0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5]:
            try:
                user32.keybd_event(vk, 0, 0x0002, 0)
            except:pass
        if self.selector:
            self.selector.close()
        super().quit()
    
    def setup_tray_icon(self):
        if not QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray_icon = QtWidgets.QSystemTrayIcon(self)
        pixmap = QtGui.QPixmap(32, 32)
        pixmap.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(pixmap)
        painter.setBrush(QtGui.QBrush(QtGui.QColor(0, 120, 212)))
        painter.setPen(QtCore.Qt.NoPen)
        painter.drawEllipse(2, 2, 30, 30)
        painter.end()
        self.tray_icon.setIcon(QtGui.QIcon(pixmap))
        menu = QtWidgets.QMenu()
        menu.addAction("Settings").triggered.connect(self.show_settings)
        menu.addAction("Quit").triggered.connect(self.quit)
        self.tray_icon.setContextMenu(menu)
        self.tray_icon.show()
    
    def show_settings(self):
        dialog = ConfigDialog()
        dialog.config_changed.connect(self.reload_configuration)
        dialog.exec_()
    
    def show_direct_apps_manager(self):
        dialog = BaseManagerDialog(None, "direct_apps")
        dialog.parent_app = self
        dialog.exec_()
    
    def show_hidden_windows_manager(self):
        dialog = BaseManagerDialog(None, "hidden_windows")
        dialog.parent_app = self
        dialog.exec_()
    
    def show_blocked_windows_manager(self):
        dialog = BaseManagerDialog(None, "blocked_apps")
        dialog.parent_app = self
        dialog.exec_()
    
    def handle_direct_app_launch(self, app_index):
        if 0 <= app_index < len(direct_apps := config_manager.get_direct_apps()):
            if (app_config := direct_apps[app_index]) and (app_config.get("path") or app_config.get("process_name")):
                launch_or_switch_app(self, app_config)
    
    def reload_configuration(self):
        print("Reloading configuration...")
        ahk_manager.stop()
        try:
            keyboard.unhook_all()
            print("Unhooked all keyboard hotkeys")
        except Exception as e:
            print(f"Error unhooking keyboard: {e}")
        
        time.sleep(0.2)
        config_manager.load_config()
        print(f"Loaded config, new hotkey: {config_manager.config.get('show_list_hotkey')}")
        clear_caches()
        
        threading.Thread(target=hotkey_listener, args=(self,), daemon=True).start()
    
    def show_app_selector(self, app_config):
        if hasattr(self, 'ready_notification') and self.ready_notification and self.ready_notification.isVisible():
            self.ready_notification.close()
        
        if not (app_windows := get_windows(filter_process=app_config["process_name"])):
            return
        current_hwnds = [w._hWnd for w in app_windows]
        ordered_hwnds = [hwnd for hwnd in self.window_order if hwnd in current_hwnds]
        for hwnd in current_hwnds:
            if hwnd not in ordered_hwnds:
                ordered_hwnds.append(hwnd)
                if hwnd not in self.window_order:
                    self.window_order.append(hwnd)
        if not (ordered_app_windows := [hwnd_to_window[hwnd] for hwnd in ordered_hwnds if hwnd in (hwnd_to_window := {w._hWnd: w for w in app_windows})]):
            return
        if self.selector and self.selector.isVisible():
            if self.selector_app_config and self.selector_app_config["process_name"] == app_config["process_name"]:
                self.selector.close()
                self.selector = self.selector_app_config = None
                return
            else:
                self.selector.close()
                self.selector = None
        self.selector = WindowSelector(ordered_app_windows)
        self.selector.show()
        self.selector.activateWindow()
        self.selector.raise_()
        self.selector.setFocus()
        self.selector_app_config = app_config
    
    def toggle_selector(self):
        if hasattr(self, 'ready_notification') and self.ready_notification and self.ready_notification.isVisible():
            self.ready_notification.close()
            
        ignored_processes = config_manager.get_blocked_process_names()
        active_process = get_active_process_name()
        if active_process and active_process.lower() in (p.lower() for p in ignored_processes):
            return
        if getattr(config_manager, "dont_show_selector", False):
            return
        
        always_hide = config_manager.config.get("always_hide_with_main_hotkey", False)
        
        if self.selector and self.selector.isVisible() and self.selector_app_config:
            if always_hide:
                if hasattr(self.selector, 'focus_check_timer'):
                    self.selector.focus_check_timer.stop()
                self.selector.close()
                self.selector = self.current_selector_app = None
                self.selector_app_config = None
                return
            else:
                if hasattr(self.selector, 'focus_check_timer'):
                    self.selector.focus_check_timer.stop()
                self.selector.close()
                self.selector = None
                self.selector_app_config = None
        elif self.selector and self.selector.isVisible():
            if hasattr(self.selector, 'focus_check_timer'):
                self.selector.focus_check_timer.stop()
            self.selector.close()
            self.selector = self.current_selector_app = None
            self.selector_app_config = None
            return
        
        current_windows = get_windows()
        current_hwnds = [w._hWnd for w in current_windows]
        self.window_order = [hwnd for hwnd in self.window_order if hwnd in current_hwnds]
        for hwnd in current_hwnds:
            if hwnd not in self.window_order:
                self.window_order.append(hwnd)
        hwnd_to_window = {w._hWnd: w for w in current_windows}
        ordered_windows = [hwnd_to_window[hwnd] for hwnd in self.window_order if hwnd in hwnd_to_window]
        if not ordered_windows:
            return
        if self.selector:
            self.selector.close()
        self.selector = WindowSelector(ordered_windows)
        self.current_selector_app = None
        self.selector_app_config = None
        self.selector.show()
        QtCore.QTimer.singleShot(50, lambda: force_selector_to_foreground(self))

def hotkey_listener(app):
    global _mouse_listener
    cfg = config_manager.config
    show_list_hotkey, ahk_enabled = cfg.get("show_list_hotkey", "alt+tab"), cfg.get("enable_ahk", True)
    on_show_list = lambda: app.show_selector_signal.emit()
    show_list_registered_ahk = False
    
    print(f"Registering hotkey: {show_list_hotkey}")
    
    if show_list_hotkey and ahk_enabled and ahk_manager.register_hotkey(show_list_hotkey, on_show_list, "Main Window List"):
        show_list_registered_ahk = True
        print(f"Registered with AHK: {show_list_hotkey}")
    elif show_list_hotkey:
        max_attempts = 3
        for attempt in range(max_attempts):
            try:
                keyboard.add_hotkey(show_list_hotkey, on_show_list, suppress=True)
                print(f"Registered with keyboard library: {show_list_hotkey}")
                break
            except Exception as e:
                if attempt < max_attempts - 1:
                    time.sleep(0.05)  
                else:
                    print(f"Failed to register show_list_hotkey after {max_attempts} attempts: {e}")
    
    ahk_success_count, keyboard_fallback_apps = 0, []
    for i, app_config in enumerate(config_manager.get_direct_apps()):
        if not (hotkey := app_config.get('hotkey')) or not app_config.get('name'):
            continue
        callback = lambda index=i: app.launch_direct_app_signal.emit(index)
        if ahk_enabled and ahk_manager.register_hotkey(hotkey, callback, app_config.get('name')):
            ahk_success_count += 1
        else:
            keyboard_fallback_apps.append((hotkey, callback))
    
    for hotkey, callback in keyboard_fallback_apps:
        try:
            keyboard.add_hotkey(hotkey, callback, suppress=True)
        except:pass
    
    if show_list_registered_ahk:
        ahk_success_count += 1
    
    if cfg.get("enable_middle_mouse", True):
        blocked_processes = config_manager.get_blocked_process_names()
        
        if _mouse_listener is not None:
            try:
                _mouse_listener.stop()
                _mouse_listener.join(timeout=0.5)
                print("Stopped existing mouse listener")
            except Exception as e:
                print(f"Error stopping existing mouse listener: {e}")
            finally:
                _mouse_listener = None
        
        if blocked_processes:
            def on_middle_click(x, y, button, pressed):
                if button == mouse.Button.middle and pressed:
                    active_process = get_active_process_name()
                    if active_process and active_process.lower() not in [p.lower() for p in blocked_processes]:
                        app.show_selector_signal.emit()
            
            try:
                _mouse_listener = mouse.Listener(on_click=on_middle_click)
                _mouse_listener.daemon = True
                _mouse_listener.start()
                print(f"Middle mouse button enabled (excluding {len(blocked_processes)} blocked apps)")
            except Exception as e:
                print(f"Failed to start middle mouse listener: {e}")
                _mouse_listener = None
        else:
            try:
                _mouse_listener = mouse.Listener(on_click=lambda x, y, button, pressed: app.show_selector_signal.emit() if button == mouse.Button.middle and pressed else None)
                _mouse_listener.daemon = True
                _mouse_listener.start()
                print("Middle mouse button enabled")
            except Exception as e:
                print(f"Failed to start middle mouse listener: {e}")
                _mouse_listener = None
    else:
        if _mouse_listener is not None:
            try:
                _mouse_listener.stop()
                _mouse_listener.join(timeout=0.5)
                print("Middle mouse button disabled and cleaned up")
            except Exception as e:
                print(f"Error stopping mouse listener: {e}")
            finally:
                _mouse_listener = None
    
    if ahk_enabled and ahk_success_count > 0:
        ahk_manager.start()
        
def main():
    
    app = MainApp(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    hotkey_thread = threading.Thread(target=hotkey_listener, args=(app,), daemon=True)
    hotkey_thread.start()
    time.sleep(0.15)
    app.ready_notification = ReadyNotification()
    app.ready_notification.show()
    
    sys.exit(app.exec_())

if __name__ == "__main__":
    main()