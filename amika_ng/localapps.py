"""本地软件使用模块（0.15.0）：让 AmikaNG 真正会「用本机软件」——探测、启动、缺则自动安装。

解决的是「能熟练在本地电脑上使用各种软件」这件事，全部在 AmikaNG 单进程里完成（子进程只用来
启动被调用的软件本身或 winget 安装器）：

  * 探测 ``discover_apps``：Windows 注册表卸载表 / App Paths、PATH、常见安装目录 + 内置软件目录
    （Office/WPS、Photoshop/GIMP/Inkscape/Blender、AutoCAD/FreeCAD/SolidWorks、VS Code/PyCharm/Git/
    Node/Python、ffmpeg/VLC/OBS/剪映/达芬奇、7-Zip/WinRAR/PowerShell、微信/QQ/钉钉/飞书/Telegram、
    Chrome/Firefox/Edge……约 45 个），返回统一记录 ``{id, name, exe, version, category, source}``；
  * 查找 ``resolve_app``：按中文别名/英文名/可执行文件名模糊匹配，例如「表格→Excel」「ps→Photoshop」
    「剪辑→剪映」「图纸→AutoCAD/FreeCAD」；
  * 启动 ``launch_app`` / 打开 ``open_target``：带参数或文件启动软件（``launch_app("excel",
    files=["报表.xlsx"])``），或交给系统默认程序打开任意文件/目录/网址；
  * 自动安装 ``install_app``：软件没装时经 winget（或 choco）自动安装，装完重新探测确认；本机没有
    winget 时给出明确的获取方式；
  * ``doctor``：统计内置目录里已装/未装、可用的安装器；``format_apps`` 输出可读清单。

配置段 ``localapps``：``enabled`` / ``cache_ttl_s`` / ``allow_install`` / ``install_timeout_s``。
"""
from __future__ import annotations

import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional

DEFAULT_LOCALAPPS_CONFIG = {
    "enabled": True,
    "cache_ttl_s": 86400,
    "allow_install": True,
    "install_timeout_s": 1800,
    "history_limit": 200,
}

_ENV_ALIASES = {
    "pf": r"%ProgramFiles%",
    "pf86": r"%ProgramFiles(x86)%",
    "localapp": r"%LOCALAPPDATA%",
    "appdata": r"%APPDATA%",
    "sys": r"%SystemRoot%\System32",
}


def _entry(id, name, category, exe_names=(), paths=(), aliases=(), winget="", choco="", website="", kind="desktop",
           builtin=False, version_arg=None):
    return {"id": id, "name": name, "category": category, "exe_names": list(exe_names), "paths": list(paths),
            "aliases": list(aliases), "winget": winget, "choco": choco, "website": website, "kind": kind,
            "builtin": builtin, "version_arg": version_arg}


# --------------------------------------------------------------------------- 内置软件目录
SOFTWARE_CATALOG = [
    # ---- 办公
    _entry("word", "Microsoft Word", "office", ["WINWORD.EXE"],
           [r"pf\Microsoft Office\root\Office*\WINWORD.EXE", r"pf86\Microsoft Office\root\Office*\WINWORD.EXE"],
           ["word", "微软word", "文档", "文字处理", "doc", "docx"], winget="Microsoft.Office",
           website="https://www.microsoft.com/microsoft-365"),
    _entry("excel", "Microsoft Excel", "office", ["EXCEL.EXE"],
           [r"pf\Microsoft Office\root\Office*\EXCEL.EXE", r"pf86\Microsoft Office\root\Office*\EXCEL.EXE"],
           ["excel", "表格", "电子表格", "xlsx", "xls"], winget="Microsoft.Office",
           website="https://www.microsoft.com/microsoft-365"),
    _entry("powerpoint", "Microsoft PowerPoint", "office", ["POWERPNT.EXE"],
           [r"pf\Microsoft Office\root\Office*\POWERPNT.EXE", r"pf86\Microsoft Office\root\Office*\POWERPNT.EXE"],
           ["powerpoint", "ppt", "幻灯片", "演示", "汇报"], winget="Microsoft.Office",
           website="https://www.microsoft.com/microsoft-365"),
    _entry("wps", "WPS Office（文字）", "office", ["wps.exe"],
           [r"localapp\Kingsoft\WPS Office\*\office6\wps.exe", r"pf\Kingsoft\WPS Office\*\office6\wps.exe"],
           ["wps", "wps文字", "金山文档"], winget="Kingsoft.WPSOffice", website="https://www.wps.com/"),
    _entry("wps_et", "WPS 表格", "office", ["et.exe"],
           [r"localapp\Kingsoft\WPS Office\*\office6\et.exe"], ["et", "wps表格", "金山表格"]),
    _entry("wps_wpp", "WPS 演示", "office", ["wpp.exe"],
           [r"localapp\Kingsoft\WPS Office\*\office6\wpp.exe"], ["wpp", "wps演示", "金山演示"]),
    _entry("libreoffice", "LibreOffice", "office", ["soffice.exe"],
           [r"pf\LibreOffice\program\soffice.exe", r"pf86\LibreOffice\program\soffice.exe"],
           ["libreoffice", "soffice", "开源办公"], winget="TheDocumentFoundation.LibreOffice",
           website="https://www.libreoffice.org/"),
    _entry("outlook", "Microsoft Outlook", "office", ["OUTLOOK.EXE"], [], ["outlook", "邮件", "邮箱"],
           winget="Microsoft.Office"),
    # ---- 设计 / 创意
    _entry("photoshop", "Adobe Photoshop", "design", ["Photoshop.exe"],
           [r"pf\Adobe\Adobe Photoshop *\Photoshop.exe"],
           ["photoshop", "ps", "修图", "图片处理", "设计"], website="https://www.adobe.com/products/photoshop.html"),
    _entry("illustrator", "Adobe Illustrator", "design", ["Illustrator.exe"],
           [r"pf\Adobe\Adobe Illustrator*\Support Files\Contents\Windows\Illustrator.exe"],
           ["illustrator", "ai", "矢量设计"], website="https://www.adobe.com/products/illustrator.html"),
    _entry("gimp", "GIMP", "design", ["gimp-3.0.exe", "gimp-3.exe", "gimp-2.10.exe", "gimp.exe"],
           [r"pf\GIMP 3\bin\gimp-3*.exe", r"pf\GIMP 2\bin\gimp-2*.exe"],
           ["gimp", "图像编辑", "开源ps"], winget="GIMP.GIMP", website="https://www.gimp.org/"),
    _entry("inkscape", "Inkscape", "design", ["inkscape.exe"], [r"pf\Inkscape\bin\inkscape.exe"],
           ["inkscape", "矢量图", "svg设计"], winget="Inkscape.Inkscape", website="https://inkscape.org/"),
    _entry("krita", "Krita", "design", ["krita.exe"], [r"pf\Krita*\bin\krita.exe"],
           ["krita", "绘画", "板绘"], winget="Krita.Krita", website="https://krita.org/"),
    _entry("blender", "Blender", "design", ["blender.exe"], [r"pf\Blender Foundation\Blender*\blender.exe"],
           ["blender", "3d", "建模", "三维", "动画"], winget="BlenderFoundation.Blender",
           website="https://www.blender.org/"),
    _entry("figma", "Figma", "design", ["Figma.exe"], [r"localapp\Figma\Figma.exe"], ["figma", "ui设计", "原型"],
           winget="Figma.Figma", website="https://www.figma.com/"),
    # ---- CAD / 工程
    _entry("autocad", "AutoCAD", "cad", ["acad.exe"], [r"pf\Autodesk\AutoCAD *\acad.exe"],
           ["autocad", "cad", "图纸", "制图", "绘图"], website="https://www.autodesk.com/products/autocad"),
    _entry("freecad", "FreeCAD", "cad", ["FreeCAD.exe"], [r"pf\FreeCAD*\bin\FreeCAD.exe"],
           ["freecad", "开源cad", "机械设计"], winget="FreeCAD.FreeCAD", website="https://www.freecad.org/"),
    _entry("solidworks", "SolidWorks", "cad", ["SLDWORKS.exe"],
           [r"pf\SOLIDWORKS Corp\SOLIDWORKS\SLDWORKS.exe"], ["solidworks", "sw", "机械制图"],
           website="https://www.solidworks.com/"),
    _entry("sketchup", "SketchUp", "cad", ["SketchUp.exe"], [r"pf\SketchUp\SketchUp *\SketchUp.exe"],
           ["sketchup", "草图大师", "室内设计"], website="https://www.sketchup.com/"),
    _entry("matlab", "MATLAB", "cad", ["matlab.exe"], [r"pf\MATLAB\*\bin\matlab.exe"],
           ["matlab", "数值计算", "仿真"], website="https://www.mathworks.com/products/matlab.html"),
    # ---- 开发
    _entry("vscode", "Visual Studio Code", "dev", ["Code.exe"],
           [r"localapp\Programs\Microsoft VS Code\Code.exe", r"pf\Microsoft VS Code\Code.exe"],
           ["vscode", "vs code", "代码编辑器", "写代码"], winget="Microsoft.VisualStudioCode",
           website="https://code.visualstudio.com/"),
    _entry("visualstudio", "Visual Studio", "dev", ["devenv.exe"], [r"pf\Microsoft Visual Studio\*\*\Common7\IDE\devenv.exe"],
           ["visualstudio", "vs", "集成开发环境"], winget="Microsoft.VisualStudio.2022.Community",
           website="https://visualstudio.microsoft.com/"),
    _entry("pycharm", "PyCharm", "dev", ["pycharm64.exe"], [r"pf\JetBrains\PyCharm*\bin\pycharm64.exe"],
           ["pycharm", "python编辑器", "python开发"], winget="JetBrains.PyCharm.Community",
           website="https://www.jetbrains.com/pycharm/"),
    _entry("notepadpp", "Notepad++", "dev", ["notepad++.exe"], [r"pf\Notepad++\notepad++.exe"],
           ["notepad++", "npp", "文本编辑器"], winget="Notepad++.Notepad++", website="https://notepad-plus-plus.org/"),
    _entry("git", "Git", "dev", ["git.exe"], [r"pf\Git\cmd\git.exe"], ["git", "版本控制"], kind="cli",
           winget="Git.Git", website="https://git-scm.com/"),
    _entry("node", "Node.js", "dev", ["node.exe"], [r"pf\nodejs\node.exe"], ["node", "nodejs", "npm", "前端"], kind="cli",
           winget="OpenJS.NodeJS.LTS", website="https://nodejs.org/"),
    _entry("python", "Python", "dev", ["python.exe"], [r"localapp\Programs\Python\Python*\python.exe"],
           ["python", "python3", "py"], kind="cli", winget="Python.Python.3.11", website="https://www.python.org/"),
    _entry("arduino", "Arduino IDE", "dev", ["arduino-ide.exe", "arduino.exe"], [r"localapp\Programs\Arduino IDE\Arduino IDE.exe"],
           ["arduino", "单片机", "嵌入式"], winget="Arduino.Arduino", website="https://www.arduino.cc/"),
    # ---- 影音媒体
    _entry("ffmpeg", "FFmpeg", "media", ["ffmpeg.exe"], [], ["ffmpeg", "视频转码", "转码", "压制"], kind="cli",
           winget="Gyan.FFmpeg", website="https://ffmpeg.org/", version_arg="-version"),
    _entry("vlc", "VLC media player", "media", ["vlc.exe"], [r"pf\VideoLAN\VLC\vlc.exe"],
           ["vlc", "播放器", "看视频"], winget="VideoLAN.VLC", website="https://www.videolan.org/vlc/"),
    _entry("obs", "OBS Studio", "media", ["obs64.exe"], [r"pf\obs-studio\bin\64bit\obs64.exe"],
           ["obs", "录屏", "直播", "推流"], winget="OBSProject.OBSStudio", website="https://obsproject.com/"),
    _entry("audacity", "Audacity", "media", ["Audacity.exe"], [r"pf\Audacity\Audacity.exe"],
           ["audacity", "音频编辑", "剪辑音频"], winget="Audacity.Audacity", website="https://www.audacityteam.org/"),
    _entry("davinci", "DaVinci Resolve", "media", ["Resolve.exe"], [r"pf\Blackmagic Design\DaVinci Resolve\Resolve.exe"],
           ["davinci", "达芬奇", "调色", "专业剪辑"], winget="BlackmagicDesign.DaVinciResolve",
           website="https://www.blackmagicdesign.com/products/davinciresolve"),
    _entry("capcut", "剪映 / CapCut", "media", ["CapCut.exe", "JianyingPro.exe"],
           [r"localapp\JianyingPro\Apps\JianyingPro.exe", r"localapp\CapCut\Apps\CapCut.exe"],
           ["剪映", "capcut", "剪辑", "视频剪辑", "短视频"], winget="ByteDance.CapCut",
           website="https://www.capcut.com/"),
    _entry("potplayer", "PotPlayer", "media", ["PotPlayerMini64.exe", "PotPlayerMini.exe"],
           [r"pf\DAUM\PotPlayer\PotPlayerMini64.exe"], ["potplayer", "播放器"], website="https://potplayer.daum.net/"),
    # ---- 工具 / 系统
    _entry("7zip", "7-Zip", "utility", ["7zFM.exe", "7z.exe"], [r"pf\7-Zip\7zFM.exe"], ["7z", "7zip", "解压", "压缩包"],
           winget="7zip.7zip", website="https://www.7-zip.org/"),
    _entry("winrar", "WinRAR", "utility", ["WinRAR.exe"], [r"pf\WinRAR\WinRAR.exe"], ["winrar", "rar", "解压", "压缩"],
           winget="RARLab.WinRAR", website="https://www.win-rar.com/"),
    _entry("imagemagick", "ImageMagick", "utility", ["magick.exe"], [r"pf\ImageMagick*\magick.exe"],
           ["imagemagick", "magick", "批量图片"], kind="cli", winget="ImageMagick.ImageMagick",
           website="https://imagemagick.org/"),
    _entry("everything", "Everything（文件搜索）", "utility", ["Everything.exe"], [r"pf\Everything\Everything.exe"],
           ["everything", "文件搜索", "找文件"], winget="voidtools.Everything",
           website="https://www.voidtools.com/"),
    _entry("powertoys", "Microsoft PowerToys", "utility", ["PowerToys.exe"],
           [r"localapp\PowerToys\PowerToys.exe"], ["powertoys", "效率工具"], winget="Microsoft.PowerToys",
           website="https://github.com/microsoft/PowerToys"),
    _entry("notepad", "记事本", "system", ["notepad.exe"], [], ["notepad", "记事本"], builtin=True),
    _entry("paint", "画图", "system", ["mspaint.exe"], [], ["paint", "画图", "mspaint"], builtin=True),
    _entry("calc", "计算器", "system", ["calc.exe"], [], ["calc", "calculator", "计算器"], builtin=True),
    _entry("cmd", "命令提示符", "system", ["cmd.exe"], [], ["cmd", "命令行", "终端"], kind="cli", builtin=True),
    _entry("powershell", "PowerShell", "system", ["powershell.exe", "pwsh.exe"], [], ["powershell", "pwsh", "终端"],
           kind="cli", builtin=True),
    _entry("explorer", "文件资源管理器", "system", ["explorer.exe"], [], ["explorer", "文件管理器", "我的电脑", "资源管理器"],
           builtin=True),
    _entry("mstsc", "远程桌面", "system", ["mstsc.exe"], [], ["mstsc", "远程桌面", "rdp"], builtin=True),
    _entry("snippingtool", "截图工具", "system", ["SnippingTool.exe", "ScreenSketch.exe"], [], ["snippingtool", "截图", "截图工具"],
           builtin=True),
    _entry("taskmgr", "任务管理器", "system", ["taskmgr.exe"], [], ["taskmgr", "任务管理器"], builtin=True),
    # ---- 通讯 / 网络
    _entry("wechat", "微信", "comm", ["Weixin.exe", "WeChat.exe"], [r"pf\Tencent\WeChat\WeChat.exe", r"pf\Tencent\Weixin\Weixin.exe"],
           ["wechat", "微信", "weixin"], winget="Tencent.WeChat", website="https://weixin.qq.com/"),
    _entry("qq", "QQ", "comm", ["QQ.exe"], [r"pf\Tencent\QQNT\QQ.exe", r"pf\Tencent\QQ\Bin\QQ.exe"],
           ["qq", "腾讯qq"], winget="Tencent.QQ", website="https://im.qq.com/"),
    _entry("dingtalk", "钉钉", "comm", ["DingTalk.exe"], [r"localapp\DingDing\DingtalkLauncher.exe"],
           ["dingtalk", "钉钉"], winget="Alibaba.DingTalk", website="https://www.dingtalk.com/"),
    _entry("feishu", "飞书 / Lark", "comm", ["Feishu.exe", "Lark.exe"],
           [r"localapp\Feishu\Feishu.exe", r"localapp\Lark\Lark.exe"], ["feishu", "飞书", "lark"],
           winget="ByteDance.Feishu", website="https://www.feishu.cn/"),
    _entry("telegram", "Telegram", "comm", ["Telegram.exe"], [r"localapp\Telegram Desktop\Telegram.exe"],
           ["telegram", "tg", "电报"], winget="Telegram.TelegramDesktop", website="https://telegram.org/"),
    _entry("zoom", "Zoom", "comm", ["Zoom.exe"], [r"localapp\Zoom\bin\Zoom.exe"], ["zoom", "视频会议"],
           winget="Zoom.Zoom", website="https://zoom.us/"),
    _entry("chrome", "Google Chrome", "comm", ["chrome.exe"],
           [r"pf\Google\Chrome\Application\chrome.exe", r"pf86\Google\Chrome\Application\chrome.exe"],
           ["chrome", "谷歌浏览器", "浏览器"], winget="Google.Chrome", website="https://www.google.com/chrome/"),
    _entry("edge", "Microsoft Edge", "comm", ["msedge.exe"],
           [r"pf86\Microsoft\Edge\Application\msedge.exe", r"pf\Microsoft\Edge\Application\msedge.exe"],
           ["edge", "浏览器", "ie"], winget="Microsoft.Edge", website="https://www.microsoft.com/edge"),
    _entry("firefox", "Mozilla Firefox", "comm", ["firefox.exe"], [r"pf\Mozilla Firefox\firefox.exe"],
           ["firefox", "火狐", "浏览器"], winget="Mozilla.Firefox", website="https://www.mozilla.org/firefox/"),
]

# --------------------------------------------------------------------------- 0.20.0：POSIX（Linux / macOS / Android Termux）软件目录
def _posix_entry(id, name, category, bins, aliases=(), pkgs=None, website=""):
    e = _entry(id, name, category, exe_names=list(bins), paths=[], aliases=list(aliases), website=website)
    e["pkgs"] = dict(pkgs or {})
    return e


# pkgs 键：apt / dnf / pacman / zypper / apk / pkg(Termux) / brew；值可为 "-cask xxx" 表示 brew cask
POSIX_APPS = [
    _posix_entry("libreoffice", "LibreOffice", "office", ["libreoffice", "soffice"],
                 ["libreoffice", "office", "文档", "表格", "幻灯片", "word", "excel", "ppt"],
                 {"apt": "libreoffice", "dnf": "libreoffice", "pacman": "libreoffice-fresh", "zypper": "libreoffice",
                  "apk": "libreoffice", "pkg": "libreoffice", "brew": "--cask libreoffice"}, "https://www.libreoffice.org/"),
    _posix_entry("gimp", "GIMP", "design", ["gimp", "gimp-2.10", "gimp-3.0"], ["gimp", "ps", "photoshop", "修图"],
                 {"apt": "gimp", "dnf": "gimp", "pacman": "gimp", "zypper": "gimp", "apk": "gimp",
                  "pkg": "gimp", "brew": "--cask gimp"}, "https://www.gimp.org/"),
    _posix_entry("inkscape", "Inkscape", "design", ["inkscape"], ["inkscape", "矢量图", "svg"],
                 {"apt": "inkscape", "dnf": "inkscape", "pacman": "inkscape", "zypper": "inkscape",
                  "apk": "inkscape", "pkg": "inkscape", "brew": "--cask inkscape"}, "https://inkscape.org/"),
    _posix_entry("blender", "Blender", "design", ["blender"], ["blender", "3d", "建模"],
                 {"apt": "blender", "dnf": "blender", "pacman": "blender", "zypper": "blender",
                  "apk": "blender", "pkg": "blender", "brew": "--cask blender"}, "https://www.blender.org/"),
    _posix_entry("krita", "Krita", "design", ["krita"], ["krita", "绘画", "画图"],
                 {"apt": "krita", "dnf": "krita", "pacman": "krita", "zypper": "krita", "apk": "krita",
                  "brew": "--cask krita"}, "https://krita.org/"),
    _posix_entry("imagemagick", "ImageMagick", "design", ["magick", "convert"], ["imagemagick", "convert", "图片转换"],
                 {"apt": "imagemagick", "dnf": "ImageMagick", "pacman": "imagemagick", "zypper": "ImageMagick",
                  "apk": "imagemagick", "pkg": "imagemagick", "brew": "imagemagick"}, "https://imagemagick.org/"),
    _posix_entry("ffmpeg", "FFmpeg", "media", ["ffmpeg"], ["ffmpeg", "视频", "转码"],
                 {"apt": "ffmpeg", "dnf": "ffmpeg", "pacman": "ffmpeg", "zypper": "ffmpeg", "apk": "ffmpeg",
                  "pkg": "ffmpeg", "brew": "ffmpeg"}, "https://ffmpeg.org/"),
    _posix_entry("vlc", "VLC", "media", ["vlc"], ["vlc", "播放器", "视频播放"],
                 {"apt": "vlc", "dnf": "vlc", "pacman": "vlc", "zypper": "vlc", "apk": "vlc",
                  "pkg": "vlc", "brew": "--cask vlc"}, "https://www.videolan.org/"),
    _posix_entry("obs", "OBS Studio", "media", ["obs"], ["obs", "录屏", "直播"],
                 {"apt": "obs-studio", "dnf": "obs-studio", "pacman": "obs-studio", "zypper": "obs-studio",
                  "apk": "obs-studio", "pkg": "obs-studio", "brew": "--cask obs"}, "https://obsproject.com/"),
    _posix_entry("audacity", "Audacity", "media", ["audacity"], ["audacity", "音频剪辑", "录音"],
                 {"apt": "audacity", "dnf": "audacity", "pacman": "audacity", "zypper": "audacity",
                  "apk": "audacity", "brew": "--cask audacity"}, "https://www.audacityteam.org/"),
    _posix_entry("kdenlive", "Kdenlive", "media", ["kdenlive"], ["kdenlive", "剪辑", "视频剪辑"],
                 {"apt": "kdenlive", "dnf": "kdenlive", "pacman": "kdenlive", "zypper": "kdenlive",
                  "apk": "kdenlive", "brew": "--cask kdenlive"}, "https://kdenlive.org/"),
    _posix_entry("7zip", "7-Zip", "utility", ["7z", "7zz", "7za"], ["7z", "7zip", "7-zip", "解压", "压缩"],
                 {"apt": "p7zip-full", "dnf": "p7zip", "pacman": "p7zip", "zypper": "p7zip", "apk": "7zip",
                  "pkg": "p7zip", "brew": "sevenzip"}, "https://www.7-zip.org/"),
    _posix_entry("git", "Git", "dev", ["git"], ["git", "版本控制"],
                 {"apt": "git", "dnf": "git", "pacman": "git", "zypper": "git", "apk": "git",
                  "pkg": "git", "brew": "git"}, "https://git-scm.com/"),
    _posix_entry("vim", "Vim", "dev", ["vim", "nvim"], ["vim", "nvim", "neovim", "编辑器"],
                 {"apt": "vim", "dnf": "vim", "pacman": "vim", "zypper": "vim", "apk": "vim",
                  "pkg": "vim", "brew": "vim"}, "https://www.vim.org/"),
    _posix_entry("code", "Visual Studio Code", "dev", ["code", "codium", "code-insiders"], ["code", "vscode", "vscodium"],
                 {"apt": "code", "dnf": "code", "pacman": "code", "zypper": "code", "brew": "--cask visual-studio-code"},
                 "https://code.visualstudio.com/"),
    _posix_entry("firefox", "Mozilla Firefox", "comm", ["firefox"], ["firefox", "火狐", "浏览器"],
                 {"apt": "firefox", "dnf": "firefox", "pacman": "firefox", "zypper": "firefox", "apk": "firefox",
                  "pkg": "firefox", "brew": "--cask firefox"}, "https://www.mozilla.org/firefox/"),
    _posix_entry("chromium", "Chromium", "comm", ["chromium", "chromium-browser", "google-chrome"], ["chromium", "chrome", "浏览器"],
                 {"apt": "chromium", "dnf": "chromium", "pacman": "chromium", "zypper": "chromium", "apk": "chromium",
                  "brew": "--cask chromium"}, "https://www.chromium.org/"),
    _posix_entry("thunderbird", "Thunderbird", "comm", ["thunderbird"], ["thunderbird", "邮件"],
                 {"apt": "thunderbird", "dnf": "thunderbird", "pacman": "thunderbird", "zypper": "thunderbird",
                  "apk": "thunderbird", "brew": "--cask thunderbird"}, "https://www.thunderbird.net/"),
    _posix_entry("telegram", "Telegram Desktop", "comm", ["telegram-desktop", "telegram"], ["telegram", "电报"],
                 {"apt": "telegram-desktop", "dnf": "telegram-desktop", "pacman": "telegram-desktop",
                  "zypper": "telegram-desktop", "apk": "telegram-desktop", "brew": "--cask telegram"}, "https://desktop.telegram.org/"),
    _posix_entry("qbittorrent", "qBittorrent", "comm", ["qbittorrent"], ["qbittorrent", "bt", "下载"],
                 {"apt": "qbittorrent", "dnf": "qbittorrent", "pacman": "qbittorrent", "zypper": "qbittorrent",
                  "apk": "qbittorrent", "brew": "--cask qbittorrent"}, "https://www.qbittorrent.org/"),
    _posix_entry("gparted", "GParted", "utility", ["gparted"], ["gparted", "分区", "磁盘"],
                 {"apt": "gparted", "dnf": "gparted", "pacman": "gparted", "zypper": "gparted",
                  "apk": "gparted"}, "https://gparted.org/"),
    _posix_entry("htop", "htop", "utility", ["htop"], ["htop", "任务管理", "进程"],
                 {"apt": "htop", "dnf": "htop", "pacman": "htop", "zypper": "htop", "apk": "htop",
                  "pkg": "htop", "brew": "htop"}, "https://htop.dev/"),
]

if os.name != "nt":
    # 非 Windows：同名 id 用 POSIX 条目替换（带 pkgs 包名映射），Windows 独占条目保留但不会被探测到
    _posix_ids = {e["id"] for e in POSIX_APPS}
    SOFTWARE_CATALOG = [e for e in SOFTWARE_CATALOG if e["id"] not in _posix_ids] + POSIX_APPS

_CATALOG_BY_ID = {e["id"]: e for e in SOFTWARE_CATALOG}


class LocalAppsError(Exception):
    """本地软件模块错误。"""


# --------------------------------------------------------------------------- 配置
def localapps_cfg(config: Optional[dict] = None) -> dict:
    cfg = dict(DEFAULT_LOCALAPPS_CONFIG)
    if isinstance(config, dict):
        part = config.get("localapps")
        if isinstance(part, dict):
            cfg.update({k: v for k, v in part.items() if v is not None})
    return cfg


def _cache_path(config: Optional[dict] = None) -> Path:
    if isinstance(config, dict):
        try:
            from .config import resolve_config_path
            return resolve_config_path(config, "data/apps/apps_cache.json")
        except Exception:
            pass
    return Path.cwd() / "data" / "apps" / "apps_cache.json"


def _history_path(config: Optional[dict] = None) -> Path:
    return _cache_path(config).parent / "launch_history.jsonl"


def list_catalog(category: Optional[str] = None, missing_only: bool = False, config: Optional[dict] = None) -> list[dict]:
    """内置软件目录（可按分类过滤；missing_only 只列本机未安装的）。"""
    entries = [e for e in SOFTWARE_CATALOG if not category or e["category"] == category]
    if missing_only:
        installed_ids = {a.get("id") for a in discover_apps(config=config)}
        entries = [e for e in entries if e["id"] not in installed_ids]
    return [{"id": e["id"], "name": e["name"], "category": e["category"], "aliases": list(e["aliases"]),
             "winget": e["winget"], "choco": e["choco"], "website": e["website"], "kind": e["kind"],
             "builtin": e["builtin"]} for e in entries]


def _norm(s) -> str:
    return re.sub(r"[\s_\-.]+", "", str(s or "").strip().lower())


def find_catalog(name: str) -> Optional[dict]:
    """按 id / 名称 / 别名 / 可执行文件名 / winget id 查找内置目录条目。"""
    raw = str(name or "").strip()
    if not raw:
        return None
    low = raw.lower()
    key = _norm(raw)
    for e in SOFTWARE_CATALOG:
        if low == e["id"].lower() or low == e["name"].lower() or low == str(e["winget"] or "").lower():
            return e
    # 别名精确 / 包含
    for e in SOFTWARE_CATALOG:
        names = [e["id"], e["name"], *e["aliases"]]
        stems = [Path(x).stem for x in e["exe_names"]]
        names += stems
        for n in names:
            if _norm(n) == key:
                return e
    for e in SOFTWARE_CATALOG:
        names = [e["name"], *e["aliases"], *[Path(x).stem for x in e["exe_names"]]]
        for n in names:
            nn = _norm(n)
            if len(nn) >= 2 and (nn in key or key in nn):
                return e
    return None


# --------------------------------------------------------------------------- 探测
def _expand(p: str) -> str:
    return os.path.expandvars(p)


def _is_exe_file(p: str) -> bool:
    try:
        return bool(p) and os.path.isfile(p) and Path(p).suffix.lower() in (".exe", ".com", ".bat", ".cmd")
    except Exception:
        return False


def _scan_path() -> list[dict]:
    out = []
    seen = set()
    for e in SOFTWARE_CATALOG:
        for exe in e["exe_names"]:
            w = shutil.which(exe)
            if w and os.path.isfile(w):
                k = os.path.normcase(os.path.abspath(w))
                if k in seen:
                    continue
                seen.add(k)
                out.append({"id": e["id"], "name": e["name"], "exe": os.path.abspath(w), "version": "",
                            "category": e["category"], "source": "path"})
    return out


def _scan_catalog_dirs() -> list[dict]:
    out = []
    for e in SOFTWARE_CATALOG:
        if not e["paths"]:
            continue
        for pattern in e["paths"]:
            pat = _expand(pattern)
            for prefix, envname in _ENV_ALIASES.items():
                if pat.lower().startswith(prefix + "\\"):
                    base = os.environ.get(envname.strip("%"), "")
                    if not base:
                        break
                    pat = base + pat[len(prefix):]
                    break
            for hit in glob.glob(pat):
                if _is_exe_file(hit):
                    out.append({"id": e["id"], "name": e["name"], "exe": os.path.abspath(hit), "version": "",
                                "category": e["category"], "source": "dirs"})
                    break
    return out


_APP_PATHS_KEYS = [
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths",
    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths",
]


def _scan_windows_registry() -> tuple[list[dict], list[dict]]:
    """返回 (匹配内置目录的条目, 注册表里其它已装软件)。经自研 selfwin 兼容层访问，非 Windows 返回空。"""
    from . import selfwin
    if not selfwin.available():
        return [], []
    matched, others = [], []
    seen_exe = set()

    def _open(hive: str, path: str):
        try:
            return selfwin.reg_open(hive, path)
        except OSError:
            return None

    # --- App Paths
    for hive in ("HKLM", "HKCU"):
        for root in _APP_PATHS_KEYS:
            k = _open(hive, root)
            if not k:
                continue
            for sub in selfwin.reg_enum_keys(k):
                sk = _open(hive, root + "\\" + sub)
                if not sk:
                    continue
                q = selfwin.reg_query(sk, "")
                val = q[0] if q else ""
                selfwin.reg_close(sk)
                exe = str(val or "").strip().strip('"')
                if not _is_exe_file(exe):
                    continue
                norm = os.path.normcase(os.path.abspath(exe))
                if norm in seen_exe:
                    continue
                stem = Path(exe).stem.lower()
                entry = None
                for e in SOFTWARE_CATALOG:
                    if stem in {Path(x).stem.lower() for x in e["exe_names"]}:
                        entry = e
                        break
                if entry:
                    seen_exe.add(norm)
                    matched.append({"id": entry["id"], "name": entry["name"], "exe": os.path.abspath(exe),
                                    "version": "", "category": entry["category"], "source": "app_paths"})
                else:
                    if re.match(r"^[\w .+-]{2,60}$", sub):
                        seen_exe.add(norm)
                        others.append({"id": "app:" + _norm(Path(sub).stem)[:32], "name": Path(sub).stem,
                                       "exe": os.path.abspath(exe), "version": "", "category": "其他",
                                       "source": "app_paths"})
            selfwin.reg_close(k)

    # --- 卸载表
    uninstall_roots = [
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
    ]
    for hive, roots in (("HKLM", uninstall_roots[:2]), ("HKCU", uninstall_roots[2:])):
        for root in roots:
            k = _open(hive, root)
            if not k:
                continue
            for sub in selfwin.reg_enum_keys(k):
                sk = _open(hive, root + "\\" + sub)
                if not sk:
                    continue
                vals = {}
                for vn in ("DisplayName", "DisplayIcon", "InstallLocation", "DisplayVersion", "Publisher", "SystemComponent"):
                    q = selfwin.reg_query(sk, vn)
                    if q is not None:
                        vals[vn] = q[0]
                selfwin.reg_close(sk)
                if not vals.get("DisplayName") or str(vals.get("SystemComponent") or "0") == "1":
                    continue
                exe = ""
                icon = str(vals.get("DisplayIcon") or "").strip()
                if icon:
                    icon = icon.split(",")[0].strip().strip('"')
                    if _is_exe_file(icon):
                        exe = icon
                if not exe:
                    loc = str(vals.get("InstallLocation") or "").strip().strip('"')
                    if loc and os.path.isdir(loc):
                        exe = _guess_exe_in_dir(loc, str(vals.get("DisplayName") or ""))
                if not exe:
                    continue
                norm = os.path.normcase(os.path.abspath(exe))
                name = str(vals.get("DisplayName")).strip()
                stem = Path(exe).stem.lower()
                entry = None
                for e in SOFTWARE_CATALOG:
                    if stem in {Path(x).stem.lower() for x in e["exe_names"]} or _norm(e["name"]) == _norm(name):
                        entry = e
                        break
                if entry:
                    if any(m["id"] == entry["id"] for m in matched):
                        continue
                    seen_exe.add(norm)
                    matched.append({"id": entry["id"], "name": entry["name"], "exe": os.path.abspath(exe),
                                    "version": str(vals.get("DisplayVersion") or ""), "category": entry["category"],
                                    "source": "registry"})
                else:
                    if norm in seen_exe:
                        continue
                    seen_exe.add(norm)
                    others.append({"id": "reg:" + (_norm(name)[:24] or "app"), "name": name,
                                   "exe": os.path.abspath(exe), "version": str(vals.get("DisplayVersion") or ""),
                                   "category": "其他", "source": "registry"})
            selfwin.reg_close(k)
    return matched, others


def _guess_exe_in_dir(loc: str, display_name: str) -> str:
    """在安装目录里找一个合理的可执行文件（最多两层，依据目录名/显示名匹配）。"""
    key = _norm(display_name)
    cands = []
    try:
        for depth in range(2):
            pattern = os.path.join(loc, *(["*"] * depth), "*.exe")
            for hit in glob.glob(pattern):
                base = Path(hit).stem.lower()
                if base in ("unins000", "uninstall", "uninst", "setup", "update", "updater", "crashreport"):
                    continue
                cands.append(hit)
    except Exception:
        return ""
    for hit in cands:
        if _norm(Path(hit).stem) and _norm(Path(hit).stem) in key:
            return hit
    return cands[0] if cands else ""


def _desktop_category(categories: str) -> str:
    """FreeDesktop Categories → 与 Windows 目录一致的分类。"""
    cats = str(categories or "")
    if "Office" in cats or "Spreadsheet" in cats or "WordProcessor" in cats or "Presentation" in cats:
        return "office"
    if any(x in cats for x in ("Graphics", "Photography", "3DGraphics", "VectorGraphics", "RasterGraphics")):
        return "design"
    if any(x in cats for x in ("Development", "IDE", "Building", "Debugger")):
        return "dev"
    if any(x in cats for x in ("AudioVideo", "Audio", "Video", "Player", "Recorder")):
        return "media"
    if any(x in cats for x in ("Network", "Chat", "Email", "InstantMessaging", "WebBrowser", "FileTransfer")):
        return "comm"
    if any(x in cats for x in ("Science", "Engineering", "Math", "Electronics", "CAD")):
        return "cad"
    return "utility"


def _parse_desktop_entry(path: str) -> Optional[dict]:
    """解析单个 .desktop 文件（FreeDesktop 规范），返回可执行记录或 None。"""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None
    in_entry = False
    kv: dict = {}
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            in_entry = s == "[Desktop Entry]"
            continue
        if not in_entry or not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        kv[k.strip()] = v.strip()
    if kv.get("Type") not in (None, "Application"):
        return None
    if str(kv.get("NoDisplay") or "").lower() == "true":
        return None
    if str(kv.get("Hidden") or "").lower() == "true":
        return None
    exec_raw = str(kv.get("Exec") or "").strip()
    if not exec_raw:
        return None
    try:
        parts = shlex.split(exec_raw)
    except Exception:
        parts = exec_raw.split()
    if not parts:
        return None
    # 跳过 env / 变量前缀，找到真正的可执行文件；去掉 %U %F 等字段码
    idx = 0
    while idx < len(parts) and (parts[idx] == "env" or "=" in parts[idx] and not parts[idx].startswith("/")):
        idx += 1
    if idx >= len(parts):
        return None
    exe0 = parts[idx]
    if exe0.startswith("sh -c") or exe0 in ("sh", "bash", "flatpak", "snap", "wine"):
        # 仍允许 flatpak/snap 启动器，只要其自身存在
        pass
    exe = shutil.which(exe0) or (exe0 if os.path.isfile(exe0) and os.access(exe0, os.X_OK) else "")
    if not exe:
        return None
    name = str(kv.get("Name[zh_CN]") or kv.get("Name[zh]") or kv.get("Name") or Path(exe).stem).strip()
    name_en = str(kv.get("Name") or name).strip()
    if name_en.lower() in ("java", "sh", "bash", "env", "python", "python3", "flatpak", "snap"):
        return None
    aliases = [name, name_en, Path(exe).stem]
    if kv.get("Name[zh_CN]"):
        aliases.append(kv.get("Name"))
    cat = _desktop_category(kv.get("Categories") or "")
    key = _norm(name_en)
    entry = None
    for e in SOFTWARE_CATALOG:
        names = [_norm(e["id"]), _norm(e["name"]), *[_norm(x) for x in e["aliases"]],
                 *[_norm(Path(x).stem) for x in e.get("exe_names") or []]]
        if key and key in names:
            entry = e
            break
    if entry:
        return {"id": entry["id"], "name": entry["name"], "exe": exe, "version": "",
                "category": entry["category"], "source": "desktop"}
    stem = re.sub(r"[^a-z0-9]+", "-", key).strip("-") or Path(exe).stem.lower()
    return {"id": "desk:" + stem[:32], "name": name_en, "exe": exe, "version": "",
            "category": cat, "source": "desktop"}


def _scan_linux_desktop() -> list[dict]:
    """扫描 Linux 桌面应用的 .desktop 文件（任何发行版通用）；Android/Termux 不适用。"""
    if not sys.platform.startswith("linux"):
        return []
    dirs = ["/usr/share/applications", "/usr/local/share/applications",
            os.path.expanduser("~/.local/share/applications"),
            "/var/lib/snapd/desktop/applications",
            "/var/lib/flatpak/exports/share/applications",
            os.path.expanduser("~/.local/share/flatpak/exports/share/applications")]
    prefix = os.environ.get("PREFIX") or ""
    if prefix:
        dirs.insert(0, os.path.join(prefix, "share", "applications"))
    out: list[dict] = []
    seen: set = set()
    for d in dirs:
        try:
            if not os.path.isdir(d):
                continue
            for fn in sorted(os.listdir(d)):
                if not fn.endswith(".desktop"):
                    continue
                rec = _parse_desktop_entry(os.path.join(d, fn))
                if not rec:
                    continue
                k = os.path.normcase(os.path.abspath(rec["exe"]))
                if k in seen:
                    continue
                seen.add(k)
                out.append(rec)
        except OSError:
            continue
    return out


def _macos_category(ls_category: str) -> str:
    c = str(ls_category or "").lower()
    if "office" in c or "productivity" in c:
        return "office"
    if "graphics" in c or "design" in c or "photography" in c:
        return "design"
    if "developer" in c:
        return "dev"
    if "video" in c or "audio" in c or "music" in c:
        return "media"
    if "network" in c or "social" in c or "communication" in c:
        return "comm"
    return "utility"


def _scan_macos_apps() -> list[dict]:
    """扫描 macOS /Applications 与 ~/Applications 下的 .app 包（Info.plist 用标准库 plistlib 解析）。"""
    if sys.platform != "darwin":
        return []
    import plistlib
    out: list[dict] = []
    seen: set = set()
    for base in ("/Applications", os.path.expanduser("~/Applications"), "/System/Applications", "/System/Applications/Utilities"):
        try:
            if not os.path.isdir(base):
                continue
            for name in sorted(os.listdir(base)):
                if not name.endswith(".app"):
                    continue
                app = os.path.join(base, name)
                info_path = os.path.join(app, "Contents", "Info.plist")
                info = {}
                try:
                    with open(info_path, "rb") as fh:
                        info = plistlib.load(fh) or {}
                except Exception:
                    pass
                exe_name = str(info.get("CFBundleExecutable") or Path(name).stem)
                exe = os.path.join(app, "Contents", "MacOS", exe_name)
                if not os.path.isfile(exe):
                    try:
                        cand = os.listdir(os.path.join(app, "Contents", "MacOS"))
                        exe = os.path.join(app, "Contents", "MacOS", cand[0]) if cand else ""
                    except OSError:
                        exe = ""
                if not exe or not os.path.isfile(exe):
                    continue
                k = os.path.normcase(os.path.abspath(exe))
                if k in seen:
                    continue
                seen.add(k)
                disp = str(info.get("CFBundleDisplayName") or info.get("CFBundleName") or Path(name).stem)
                key = _norm(disp)
                entry = None
                for e in SOFTWARE_CATALOG:
                    names = [_norm(e["id"]), _norm(e["name"]), *[_norm(x) for x in e["aliases"]], _norm(Path(name).stem)]
                    if key and key in names:
                        entry = e
                        break
                out.append({"id": entry["id"] if entry else "mac:" + (re.sub(r"[^a-z0-9]+", "-", key).strip("-")[:32] or "app"),
                            "name": entry["name"] if entry else disp, "exe": exe,
                            "version": str(info.get("CFBundleShortVersionString") or ""),
                            "category": entry["category"] if entry else _macos_category(info.get("LSApplicationCategoryType") or ""),
                            "source": "appbundle"})
        except OSError:
            continue
    return out


def _exe_record_ok(rec: dict) -> bool:
    exe = str(rec.get("exe") or "")
    if os.name == "nt":
        return exe.lower().endswith((".exe", ".com", ".bat", ".cmd"))
    return bool(exe)


def _merge_apps(*groups) -> list[dict]:
    out, idx, seen_ids = [], {}, set()
    for group in groups:
        for rec in group:
            if not _exe_record_ok(rec):
                continue
            rid = str(rec.get("id") or "")
            if rid and not rid.startswith(("desk:", "mac:", "reg:")):
                if rid in seen_ids:
                    continue
                seen_ids.add(rid)
            k = os.path.normcase(os.path.abspath(rec["exe"]))
            if k in idx:
                prev = idx[k]
                if not prev.get("version") and rec.get("version"):
                    prev["version"] = rec["version"]
                continue
            idx[k] = rec
            out.append(rec)
    cat_order = {"office": 0, "design": 1, "cad": 2, "dev": 3, "media": 4, "utility": 5, "system": 6, "comm": 7, "其他": 8}
    out.sort(key=lambda a: (cat_order.get(a.get("category"), 9), a.get("name", "").lower()))
    return out


def discover_apps(config: Optional[dict] = None, *, refresh: bool = False, use_cache: bool = True,
                  include_other: bool = True) -> list[dict]:
    """探测本机已安装软件，返回记录列表。缓存默认 24 小时，refresh=True 强制重扫。"""
    cfg = localapps_cfg(config)
    cache = _cache_path(config)
    ttl = float(cfg.get("cache_ttl_s") or 0)
    if use_cache and not refresh and ttl > 0 and cache.is_file():
        try:
            payload = json.loads(cache.read_text(encoding="utf-8"))
            if time.time() - float(payload.get("ts") or 0) < ttl and isinstance(payload.get("apps"), list):
                apps = [a for a in payload["apps"] if _exe_record_ok(a) and (os.name == "nt" or os.path.exists(str(a.get("exe") or "")))]
                return [a for a in apps if include_other or a.get("category") != "其他"]
        except Exception:
            pass
    if os.name == "nt":
        matched_reg, other_reg = _scan_windows_registry()
        apps = _merge_apps(_scan_path(), _scan_catalog_dirs(), matched_reg)
        if include_other:
            apps = _merge_apps(apps, other_reg)
    else:
        apps = _merge_apps(_scan_path())
        if sys.platform == "darwin":
            apps = _merge_apps(apps, _scan_macos_apps())
        elif sys.platform.startswith("linux"):
            apps = _merge_apps(apps, _scan_linux_desktop())
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"ts": time.time(), "apps": apps}, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass
    return apps


def resolve_app(name: str, apps: Optional[list[dict]] = None, config: Optional[dict] = None) -> Optional[dict]:
    """把用户说的软件名/别名/路径解析成本机已安装的可执行文件记录；找不到返回 None。"""
    raw = str(name or "").strip().strip('"')
    if not raw:
        return None
    p = Path(os.path.expanduser(raw))
    if p.is_file():
        return {"id": p.stem.lower(), "name": p.stem, "exe": str(p.resolve()), "version": "",
                "category": "其他", "source": "path"}
    if apps is None:
        apps = discover_apps(config=config)
    entry = find_catalog(raw)
    if entry:
        for a in apps:
            if a.get("id") == entry["id"]:
                return a
        # 目录里没匹配到，再按 exe 名在全量软件里找
        stems = {Path(x).stem.lower() for x in entry["exe_names"]}
        for a in apps:
            if Path(a["exe"]).stem.lower() in stems:
                return a
    key = _norm(raw)
    # 精确匹配名称 / id
    for a in apps:
        if _norm(a.get("name")) == key or _norm(Path(a["exe"]).stem) == key or a.get("id", "").lower() == raw.lower():
            return a
    # 别名子串匹配（过滤 app/launcher 这类过于宽泛的通用可执行名，避免误命中无关软件）
    generic = {"app", "apps", "application", "main", "index", "launcher", "electron", "resources", "start", "run"}
    for a in apps:
        exe_stem = Path(a.get("exe") or "").stem.lower()
        if exe_stem in generic:
            continue
        names = [_norm(a.get("name")), _norm(exe_stem)]
        ce = _CATALOG_BY_ID.get(a.get("id") or "")
        if ce:
            names += [_norm(x) for x in ce["aliases"]]
        if any(k and k not in generic and len(k) >= 3 and (k in key or (len(key) >= 3 and key in k)) for k in names):
            return a
    return None


def _resolve_installed_exact(entry: Optional[dict], raw: str, apps: list[dict]) -> Optional[dict]:
    """安装后复查专用：只认 id / 目录 exe 名精确命中，不做模糊匹配，避免把无关软件当安装成功。"""
    if entry:
        for a in apps:
            if a.get("id") == entry["id"]:
                return a
        stems = {Path(x).stem.lower() for x in (entry.get("exe_names") or [])}
        for a in apps:
            if Path(a.get("exe") or "").stem.lower() in stems:
                return a
    key = _norm(raw)
    for a in apps:
        if _norm(a.get("name")) == key or a.get("id", "").lower() == raw.lower():
            return a
    return None


# --------------------------------------------------------------------------- 启动 / 打开
def _record_history(config, rec: dict) -> None:
    try:
        hp = _history_path(config)
        hp.parent.mkdir(parents=True, exist_ok=True)
        with open(hp, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def launch_app(name_or_path: str, *, args: Optional[list] = None, files: Optional[list] = None,
               wait: bool = False, timeout_s: float = 120.0, dry_run: bool = False,
               config: Optional[dict] = None, auto_install: bool = False, log: Optional[Callable[[str], None]] = None,
               apps: Optional[list[dict]] = None) -> dict:
    """启动本机软件（可带参数与文件）；找不到时返回明确提示，auto_install=True 则先自动安装再启动。"""
    cfg = localapps_cfg(config)
    if cfg.get("enabled") is False:
        return {"ok": False, "error": "localapps.enabled=false，已禁用本机软件调用"}
    raw = str(name_or_path or "").strip().strip('"')
    if not raw:
        return {"ok": False, "error": "软件名为空"}
    rec = resolve_app(raw, apps=apps, config=config)
    if rec is None and auto_install:
        entry = find_catalog(raw)
        if entry is None or not entry.get("winget"):
            return {"ok": False, "error": f"未找到本机软件「{raw}」，且内置目录中没有可自动安装的对应项",
                    "hint": "可运行 amika-ng apps list 查看内置目录，或用 app_launch 指定可执行文件路径"}
        if log:
            log(f"[apps] 未找到「{raw}」，正在自动安装 {entry['name']} …")
        res = install_app(entry["id"], config=config, log=log)
        if not res.get("ok"):
            return {"ok": False, "error": f"自动安装失败：{res.get('error') or res.get('output_tail', '')[-300:]}",
                    "install": res}
        rec = _resolve_installed_exact(entry, entry["id"], discover_apps(config=config, refresh=True))
        if rec is None:
            return {"ok": False, "error": f"{entry['name']} 安装命令已执行，但重新探测仍未找到可执行文件",
                    "install": res}
    if rec is None:
        entry = find_catalog(raw)
        hint = f"可运行 amika-ng apps install {entry['id']} 自动安装" if entry and entry.get("winget") else \
            "可在内置目录里查看支持自动安装的软件：amika-ng apps list --missing"
        out = {"ok": False, "error": f"本机未找到软件「{raw}」", "hint": hint}
        if entry:
            out["catalog"] = {"id": entry["id"], "name": entry["name"], "category": entry["category"],
                              "winget": entry["winget"], "website": entry["website"]}
        return out
    cmd = [rec["exe"]]
    if args:
        cmd += [str(a) for a in args]
    if files:
        cmd += [str(Path(f).expanduser()) for f in files]
    res = {"ok": True, "id": rec.get("id"), "name": rec.get("name"), "exe": rec["exe"], "cmd": cmd,
           "dry_run": bool(dry_run)}
    if dry_run:
        return res
    try:
        kwargs = {"close_fds": True}
        if os.name == "nt" and not wait:
            kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        if os.name != "nt" and not wait:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **kwargs)
        res["pid"] = proc.pid
        if wait:
            try:
                res["exit_code"] = proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                proc.kill()
                res["exit_code"] = -9
                res["warning"] = f"等待超过 {timeout_s}s，已结束进程"
        _record_history(config, {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "exe": rec["exe"], "cmd": cmd,
                                 "pid": res.get("pid")})
        return res
    except Exception as exc:
        return {"ok": False, "error": f"启动失败：{type(exc).__name__}: {exc}", "exe": rec["exe"], "cmd": cmd}


def open_target(target: str, config: Optional[dict] = None) -> dict:
    """用系统默认程序打开文件 / 目录 / 网址。"""
    raw = str(target or "").strip().strip('"')
    if not raw:
        return {"ok": False, "error": "目标为空"}
    if re.match(r"^https?://", raw, re.I):
        try:
            import webbrowser
            webbrowser.open(raw)
            return {"ok": True, "target": raw, "via": "browser"}
        except Exception as exc:
            return {"ok": False, "error": f"打开链接失败：{exc}", "target": raw}
    p = Path(os.path.expanduser(raw))
    if not p.exists():
        return {"ok": False, "error": f"路径不存在：{p}", "target": raw}
    try:
        if os.name == "nt":
            os.startfile(str(p))  # type: ignore[attr-defined]
            return {"ok": True, "target": str(p.resolve()), "via": "shell"}
        import subprocess as _sp
        if sys.platform == "darwin":
            opener = "open"
        elif _which("termux-open"):
            opener = "termux-open"
        else:
            opener = "xdg-open"
        _sp.Popen([opener, str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=(os.name != "nt"))
        return {"ok": True, "target": str(p.resolve()), "via": opener}
    except Exception as exc:
        return {"ok": False, "error": f"打开失败：{type(exc).__name__}: {exc}", "target": str(p)}


# --------------------------------------------------------------------------- 安装
def _which(name: str) -> Optional[str]:
    return shutil.which(name) or shutil.which(name + ".exe")


def _decode(b: bytes) -> str:
    for enc in ("utf-8", "mbcs", "gbk", "latin-1"):
        try:
            return b.decode(enc, errors="replace")
        except Exception:
            continue
    return b.decode("utf-8", errors="replace")


def _run_command(cmd: list, timeout_s: float = 1800.0, log: Optional[Callable[[str], None]] = None) -> dict:
    """运行安装器命令并收集输出（可注入替换，便于测试）。"""
    tail = ""
    timed_out = False
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    except Exception as exc:
        return {"exit_code": -1, "output_tail": "", "timed_out": False, "error": f"{type(exc).__name__}: {exc}"}
    deadline = time.time() + float(timeout_s or 1800)
    try:
        assert proc.stdout is not None
        while True:
            line_b = proc.stdout.readline()
            if line_b:
                line = _decode(line_b).rstrip()
                if line:
                    if log:
                        try:
                            log(line)
                        except Exception:
                            pass
                    tail = (tail + line + "\n")[-6000:]
                continue
            if proc.poll() is not None:
                break
            if time.time() > deadline:
                timed_out = True
                try:
                    proc.kill()
                except Exception:
                    pass
                break
            time.sleep(0.05)
        rc = proc.wait(timeout=10) if not timed_out else -9
    except Exception as exc:
        try:
            proc.kill()
        except Exception:
            pass
        return {"exit_code": -1, "output_tail": tail, "timed_out": timed_out, "error": f"{type(exc).__name__}: {exc}"}
    return {"exit_code": rc, "output_tail": tail, "timed_out": timed_out}


def _winget_available() -> Optional[str]:
    return _which("winget")


def _choco_available() -> Optional[str]:
    return _which("choco")


def _privileged(cmd: list) -> list:
    """POSIX 安装需要提权：root 直接执行；有免密 sudo/doas 时加上；否则原样执行并让系统报错。"""
    try:
        if os.geteuid() == 0:
            return cmd
    except Exception:
        pass
    for helper in ("sudo", "doas"):
        if shutil.which(helper):
            try:
                args = [helper, "-n", "true"] if helper == "sudo" else [helper, "-n", "true"]
                rc = subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4).returncode
                if rc == 0:
                    return [helper, "-n"] + cmd
            except Exception:
                continue
    return cmd


def _posix_pkg_and_cmd(entry: Optional[dict], raw: str):
    """按当前平台（Linux 发行版 / macOS / Termux）选择包管理器和安装命令。返回 (manager, pkg, cmd) 或抛出信息。"""
    from . import platforms as _plat
    p = _plat.detect_platform()
    mgr = p.get("package_manager") or "unknown"
    if mgr in ("unknown", ""):
        mgr = "brew" if _which("brew") else mgr
    if entry is None:
        return mgr, None, None
    pkgs = entry.get("pkgs") or {}
    pkg = pkgs.get(mgr) or ""
    if not pkg:
        return mgr, None, None
    if mgr == "apt":
        base = ["apt-get", "install", "-y", pkg]
    elif mgr == "dnf":
        base = ["dnf", "install", "-y", pkg]
    elif mgr == "pacman":
        base = ["pacman", "-S", "--noconfirm", "--needed", pkg]
    elif mgr == "zypper":
        base = ["zypper", "--non-interactive", "install", pkg]
    elif mgr == "apk":
        base = ["apk", "add", pkg]
    elif mgr == "pkg":
        base = [shutil.which("pkg") or "pkg", "install", "-y", pkg]
    elif mgr == "brew":
        exe = _which("brew") or "brew"
        parts = pkg.split()
        base = [exe, "install", *parts]
    elif mgr == "xbps":
        base = ["xbps-install", "-y", pkg]
    elif mgr == "eopkg":
        base = ["eopkg", "install", "-y", pkg]
    else:
        return mgr, pkg, None
    if mgr in ("pkg", "brew"):
        return mgr, pkg, base
    return mgr, pkg, _privileged(base)


def _install_app_posix(entry: Optional[dict], raw: str, *, timeout_s: float, config=None,
                       log: Optional[Callable[[str], None]] = None, dry_run: bool = False,
                       method: str = "auto") -> dict:
    """Linux / macOS / Android(Termux) 自动安装：apt/dnf/pacman/zypper/apk/pkg/brew。"""
    from . import platforms as _plat
    p = _plat.detect_platform()
    try:
        mgr, pkg, cmd = _posix_pkg_and_cmd(entry, raw)
    except Exception as exc:
        return {"ok": False, "error": f"解析安装命令失败：{exc}"}
    if entry is None:
        return {"ok": False, "error": f"内置软件目录中没有「{raw}」，且本机未找到该软件",
                "hint": f"当前系统：{p['os_label']} / {p['distro_name']} / {p['arch_label']}；可运行 amika-ng apps list 查看可用软件"}
    if not pkg or cmd is None:
        hint = f"当前系统（{p['distro_name']}，包管理器 {mgr}）没有该软件的可自动安装包名"
        if entry.get("website"):
            hint += f"，请从官网下载或使用系统应用商店：{entry['website']}"
        return {"ok": False, "error": f"「{entry['name']}」无法通过 {mgr} 自动安装", "hint": hint,
                "catalog": {"id": entry["id"], "name": entry["name"], "website": entry.get("website")}}
    out = {"ok": False, "id": entry.get("id") or raw, "name": entry.get("name") or raw, "method": mgr,
           "package": pkg, "cmd": cmd}
    if dry_run:
        out.update({"ok": True, "dry_run": True})
        return out
    if log:
        log(f"[apps] 正在用 {mgr} 安装 {entry['name']}（{pkg}）…")
    run = _run_command(cmd, timeout_s=timeout_s, log=log)
    out.update({"exit_code": run.get("exit_code"), "timed_out": run.get("timed_out"),
                "output_tail": (run.get("output_tail") or "")[-1500:]})
    if run.get("error"):
        out["error"] = run["error"]
    try:
        fresh = discover_apps(config=config, refresh=True)
        after = _resolve_installed_exact(entry, raw, fresh)
    except Exception:
        after = None
    if after is not None:
        out.update({"ok": True, "installed": True, "exe": after.get("exe"), "name": after.get("name")})
    else:
        rc = run.get("exit_code")
        err = out.get("error") or ("安装超时" if run.get("timed_out") else
                                   f"安装器返回码 {rc}，但未探测到该软件（可能缺少管理员权限：请用 sudo 重试，或安装后重开终端）")
        out.update({"ok": False, "installed": False, "error": err,
                    "hint": "可手动执行上面的 cmd 命令查看详细报错"})
    return out


def install_app(name: str, *, method: str = "auto", timeout_s: Optional[float] = None,
                config: Optional[dict] = None, log: Optional[Callable[[str], None]] = None,
                dry_run: bool = False) -> dict:
    """自动安装软件（Windows: winget/choco；Linux/macOS/Android: apt/dnf/pacman/zypper/apk/brew/pkg）。装完会重新探测确认。"""
    cfg = localapps_cfg(config)
    if cfg.get("allow_install", True) is False:
        return {"ok": False, "error": "localapps.allow_install=false，已禁止自动安装软件"}
    raw = str(name or "").strip()
    if not raw:
        return {"ok": False, "error": "软件名为空"}
    entry = find_catalog(raw)
    installed = resolve_app(raw, config=config)
    if installed is not None:
        return {"ok": True, "already_installed": True, "id": installed.get("id"), "name": installed.get("name"),
                "exe": installed.get("exe"), "note": "本机已安装"}
    timeout_s = float(timeout_s or cfg.get("install_timeout_s") or 1800)
    if os.name != "nt":
        return _install_app_posix(entry, raw, timeout_s=timeout_s, config=config, log=log, dry_run=dry_run, method=method)
    methods = [method.lower()] if method and method.lower() != "auto" else ["winget", "choco"]
    pkg = None
    chosen = None
    winget_exe = _winget_available()
    choco_exe = _choco_available()
    if "winget" in methods:
        wid = (entry or {}).get("winget") or (raw if re.match(r"^[\w.-]+\.[\w.-]+$", raw) else "")
        if wid and winget_exe:
            chosen, pkg, cmd = "winget", wid, [
                winget_exe, "install", "--id", wid, "-e", "--silent",
                "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"]
        elif "winget" in methods and method.lower() == "winget" and not winget_exe:
            return {"ok": False, "error": "本机没有 winget（应用安装程序）。可从 Microsoft Store 安装「应用安装程序」，或在 https://github.com/microsoft/winget-cli/releases 下载后重试。"}
    if chosen is None and "choco" in methods:
        cid = (entry or {}).get("choco")
        if cid and choco_exe:
            chosen, pkg, cmd = "choco", cid, [choco_exe, "install", "-y", cid]
    if chosen is None:
        if entry is None:
            return {"ok": False, "error": f"内置软件目录中没有「{raw}」，且本机未找到该软件",
                    "hint": "可先用 amika-ng apps list 查看内置目录（含自动安装支持）"}
        if not (entry.get("winget") or entry.get("choco")):
            return {"ok": False, "error": f"「{entry['name']}」没有公开的自动安装包（例如商业授权软件），请从官网下载安装",
                    "catalog": {"id": entry["id"], "name": entry["name"], "website": entry["website"]}}
        return {"ok": False, "error": f"未找到可用的安装器（需要 winget 或 choco）",
                "hint": f"可从 {entry.get('website') or '官网'} 手动下载安装；Windows 11 一般自带 winget"}
    out = {"ok": False, "id": (entry or {}).get("id") or raw, "name": (entry or {}).get("name") or raw,
           "method": chosen, "package": pkg, "cmd": cmd}
    if dry_run:
        out.update({"ok": True, "dry_run": True})
        return out
    if log:
        log(f"[apps] 正在用 {chosen} 安装 {(entry or {}).get('name') or raw}（{pkg}）…")
    run = _run_command(cmd, timeout_s=timeout_s, log=log)
    out.update({"exit_code": run.get("exit_code"), "timed_out": run.get("timed_out"),
                "output_tail": (run.get("output_tail") or "")[-1500:]})
    if run.get("error"):
        out["error"] = run["error"]
    # 复查：刷新探测缓存
    try:
        fresh = discover_apps(config=config, refresh=True)
        after = _resolve_installed_exact(entry, raw, fresh)
    except Exception:
        after = None
    if after is not None:
        out.update({"ok": True, "installed": True, "exe": after.get("exe"), "name": after.get("name")})
    else:
        out.update({"ok": False, "installed": False,
                    "error": out.get("error") or ("安装超时" if run.get("timed_out") else
                                                    f"安装器返回码 {run.get('exit_code')}，但未探测到该软件（可能仍需完成安装向导或重启）")})
    return out


def doctor(config: Optional[dict] = None) -> dict:
    """本机软件环境体检：内置目录覆盖情况、可用安装器、缓存位置。"""
    from . import platforms as _plat
    p = _plat.detect_platform()
    pm = p.get("package_manager") or "unknown"
    apps = discover_apps(config=config, refresh=True)
    ids = {a.get("id") for a in apps}
    # 非 Windows 只统计适用于本平台的目录条目（带 pkgs 包名映射的 POSIX 条目）
    pool = [e for e in SOFTWARE_CATALOG if os.name == "nt" or e.get("pkgs")]
    installed = [e for e in pool if e["id"] in ids]
    missing = [e for e in pool if e["id"] not in ids]

    def _auto(e: dict) -> bool:
        if os.name == "nt":
            return bool(e.get("winget") or e.get("choco"))
        return bool((e.get("pkgs") or {}).get(pm))

    return {
        "ok": True,
        "catalog": len(pool),
        "installed_catalog": len(installed),
        "missing": [{"id": e["id"], "name": e["name"], "category": e["category"], "winget": e["winget"],
                     "package": (e.get("pkgs") or {}).get(pm)} for e in missing],
        "installed_ids": [e["id"] for e in installed],
        "installers": {"winget": _winget_available(), "choco": _choco_available(),
                       "pip": _which("pip") or (sys.executable if True else None),
                       **({"apt": _which("apt-get") or False, "dnf": _which("dnf") or False,
                           "pacman": _which("pacman") or False, "zypper": _which("zypper") or False,
                           "apk": _which("apk") or False, "pkg": _which("pkg") or False,
                           "brew": _which("brew") or False} if os.name != "nt" else {})},
        "auto_installable": len([e for e in missing if _auto(e)]),
        "cache": str(_cache_path(config)),
        "total_discovered": len(apps),
        "platform": {"os": p["os"], "distro": p["distro_id"], "arch": p["arch"], "package_manager": pm},
    }


def format_apps(apps: list[dict], limit: int = 80) -> str:
    """把软件清单整理成可读文本。"""
    if not apps:
        return "（没有探测到任何软件）"
    lines = []
    cur = None
    labels = {"office": "办公", "design": "设计/创意", "cad": "CAD/工程", "dev": "开发", "media": "影音媒体",
              "utility": "工具", "system": "系统自带", "comm": "通讯/网络", "其他": "其它已装软件"}
    for a in apps[:limit]:
        cat = a.get("category") or "其他"
        if cat != cur:
            cur = cat
            lines.append(f"【{labels.get(cat, cat)}】")
        ver = f"  v{a['version']}" if a.get("version") else ""
        lines.append(f"  {a.get('name')}{ver}  —  {a.get('exe')}")
    if len(apps) > limit:
        lines.append(f"… 共 {len(apps)} 项，仅显示前 {limit} 项")
    return "\n".join(lines)


def missing_summary(config: Optional[dict] = None, limit: int = 20) -> str:
    """内置目录里未安装、但可一键自动安装的软件。"""
    ids = {a.get("id") for a in discover_apps(config=config)}
    if os.name != "nt":
        from . import platforms as _plat
        pm = _plat.detect_platform().get("package_manager") or "unknown"
        miss = [e for e in SOFTWARE_CATALOG if e["id"] not in ids and (e.get("pkgs") or {}).get(pm)]
    else:
        miss = [e for e in SOFTWARE_CATALOG if e["id"] not in ids and (e["winget"] or e["choco"])]
    if not miss:
        return "内置目录里的常用软件都已安装。"
    lines = [f"本机未装、可自动安装的常用软件（{len(miss)} 项，显示前 {min(limit, len(miss))}）："]
    for e in miss[:limit]:
        lines.append(f"  {e['name']}（id: {e['id']}，{e['category']}）")
    lines.append("安装：amika-ng apps install <id>    或对我说「/安装 <名字>」")
    return "\n".join(lines)