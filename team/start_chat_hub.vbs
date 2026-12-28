' 青龙研发组 · 老板直聊台启动脚本（双击即可）
Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "C:\Users\Terry\DoubaoWork\AmikaTest\team"
WshShell.Run """C:\Users\Terry\AppData\Local\Programs\Python\Python311\pythonw.exe"" ""C:\Users\Terry\DoubaoWork\AmikaTest\team\chat_hub.py"" --host 127.0.0.1 --port 8765 --no-open", 0, False
WScript.Sleep 1800
WshShell.Run "http://127.0.0.1:8765/", 1, False