"""助教用来检查配置是否生效的小脚本。"""
import configparser

cfg = configparser.ConfigParser()
cfg.read("config.ini", encoding="utf-8")
debug = cfg.getboolean("app", "debug")

print("check.py: config.ini 读取成功")
print(f"check.py: app.debug = {debug}")
if debug:
    print("check.py: 注意，debug 仍处于开启状态")
else:
    print("check.py: 配置校验通过，debug 已关闭")
