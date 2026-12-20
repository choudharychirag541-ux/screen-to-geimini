Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "C:\Users\ASUS\OneDrive\Documents\GitHub\screen-to-geimini"
WshShell.Run "pythonw app.py", 0, False
