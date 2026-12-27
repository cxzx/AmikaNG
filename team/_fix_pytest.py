import pathlib

p = pathlib.Path(__file__).with_name("orchestrator.py")
s = p.read_text(encoding="utf-8")
old_t = 'subprocess.run([sys.executable, "-m", "pytest"'
new_t = 'subprocess.run([_test_python(), "-m", "pytest"'
old_c = 'subprocess.run([sys.executable, "-m", "py_compile"'
new_c = 'subprocess.run([_test_python(), "-m", "py_compile"'
n1, n2 = s.count(old_t), s.count(old_c)
s = s.replace(old_t, new_t).replace(old_c, new_c)
p.write_text(s, encoding="utf-8")
print("替换 pytest:", n1, " py_compile:", n2)