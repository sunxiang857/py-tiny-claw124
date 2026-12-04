workspace/ —— TinyClaw 的工作目录（大作业第四部分的任务场景）

助教每周的文件工作，这里准备了：
  a.txt / b.txt / c.txt  三份学生运行日志（2 份 PASS、1 份 FAIL）
  scores.csv             实验成绩记录
  config.ini             助教脚本用的配置文件（debug = true）
  check.py               读取 config.ini 并校验配置的小脚本

场景 A：读取 a.txt、b.txt、c.txt，把内容汇总后写进 summary.txt
        → 触发「一轮 3 个只读调用并发」+「一轮写文件串行」
场景 B：把 config.ini 里的 debug 改成 false，然后运行 check.py 确认配置生效
        → 触发「一轮 2 个只读调用并发」+「连续写操作串行」

注：运行 scripts/record_demo.py 会自动把这些文件还原为初始状态，
    summary.txt 是智能体运行时生成的结果文件。
