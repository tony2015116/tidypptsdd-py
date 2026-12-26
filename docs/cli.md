# 命令行

`tidypptsdd.exe` 不带参数时打开窗口；带参数时是命令行，使用窗口里保存的设置。

```text
tidypptsdd.exe run                                     下载昨天的数据（当前站点、测定站和保存文件夹）
tidypptsdd.exe run --start 2024-02-18 --end 2024-02-19 下载一段日期
tidypptsdd.exe run --days-ago 2                        下载前天的数据
tidypptsdd.exe run --start 2024-02-18 --again          已下载完整的也重新下载（默认跳过）
tidypptsdd.exe run --catch-up 14                       下载昨天的，并补下之前 14 天里缺少的（默认 7，0 为不补）
tidypptsdd.exe run --profile 二场 --locations batch1    指定站点和测定站/分组
tidypptsdd.exe run --out D:\csv                        指定保存文件夹
tidypptsdd.exe run --browser chrome                     指定浏览器
tidypptsdd.exe run --log batch1                        日志写到 logs\\batch1.log（定时任务用）
tidypptsdd.exe run --show-browser                      显示浏览器窗口（默认后台运行）
tidypptsdd.exe alerts --profile 一场                    删除系统关注并记入历史（见“删除系统关注”）
tidypptsdd.exe selftest --out D:\tmp                   自检：窗口和浏览器组件能否启动
```

用 Python 安装时，把 `tidypptsdd.exe` 换成 `tidypptsdd`（或 `python -m tidypptsdd`）。

## 密码

`run` 依次使用：

1. 环境变量 `NEDAP_PASSWORD`；
2. 该站点在窗口里“记住”的密码。

都没有时报错退出。

## 日志和退出码

`tidypptsdd.exe` 是窗口程序，命令行运行时不在控制台显示信息，日志写在 `%APPDATA%\tidypptsdd\last-run.log`，用了 `--log 名称` 时写在 `%APPDATA%\tidypptsdd\logs\名称.log`（每次运行覆盖）。

| 退出码 | 含义 |
|---|---|
| 0 | 全部下载成功 |
| 1 | 部分测定站或日期失败，见日志 |
| 2 | 没有开始下载：设置不对、登录失败、浏览器无法启动等 |
