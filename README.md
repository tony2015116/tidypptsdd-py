# tidypptsdd-py：测定站 CSV 浏览器下载工具

把 R 包 [tidypptsdd](https://github.com/tony2015116/tidypptsdd) 的
`download_csv_auto()`（用 Chrome 或 Edge 下载 CSV）做成 Windows 桌面程序，
**不需要安装 R 或 Python**，电脑上有 Chrome 或 Edge 就行，也不用另外下载浏览器驱动。

网站：<https://tony2015116.github.io/tidypptsdd-py/>

![桌面程序](docs/assets/img/main-window.png)

## 功能

- **多套站点**：网址、用户名和（可选）密码保存成“一场”“二场”等站点，下拉切换；密码用 Windows 加密（DPAPI）保存，只有当前 Windows 用户能读取。
- **测定站分组**：测定站可写 `606, 607`、`601-610`、`210-205`，或分组名，例如 `batch1` = `101,102,103 210-205`；分组里也能引用别的分组。
- **运行信息**：进度条、计数和彩色日志（有数据 / 无数据 / 失败）。
- **多个定时任务**：每个任务有自己的站点、测定站/分组、保存文件夹和时间，每天下载昨天的数据，并补上最近 7 天缺少的；“所有定时任务”里查看下次运行、上次结果，可修改（测定站可从下拉列表选分组，保存文件夹可一键“同首页”）、立即运行（实时显示进度）、暂停和恢复、看日志、删除。
- **删除系统关注**：主窗口的“系统关注”页签，立即或每隔 N 分钟（如 10 分钟）删除“维护 > 系统关注”里的警报，删除前记入历史，并按警报类型和测定站统计累计次数、最近一次时间。见[文档](https://tony2015116.github.io/tidypptsdd-py/alerts/)。
- **两类网站**：报表菜单是“下载CSV数据”，或“下载动物CSV数据”和“下载区域CSV数据”（自动用“下载区域CSV数据”）。

## 使用

1. 在 [Releases](https://github.com/tony2015116/tidypptsdd-py/releases) 下载 `tidypptsdd-windows.zip`，解压到固定的文件夹（如 `D:\tidypptsdd`）。
2. 双击 `tidypptsdd.exe`，选站点（或新建并“保存站点”），填测定站编号或分组、日期、保存文件夹，选 Edge 或 Chrome。
3. 点“开始下载”。程序打开浏览器登录，在报表菜单里按文字找到“下载CSV数据”（有些网站是“下载区域CSV数据”），逐台测定站、逐天下载。

文件的命名和分类与 R 包相同：

```
保存文件夹/
  NonEmptyCSVs/606/location606_2024-02-18data_2024-02-19download.csv
  EmptyCSVs/999/location999_2024-02-18data_2024-02-19download.csv
```

设置保存在 `%APPDATA%\tidypptsdd\config.json`。

### 每天定时下载

选好站点（勾选“记住密码”并保存）、测定站或分组和保存文件夹，填名称和时间，点“添加定时”。任务建在 Windows 任务计划程序的 `tidypptsdd` 文件夹里（电脑需开机并登录）。点“所有定时任务…”查看和管理；选中后点“立即运行”，主窗口的运行信息会实时显示这个任务的进度。

### 命令行

```
tidypptsdd.exe run                                     按保存的设置下载昨天的数据
tidypptsdd.exe run --start 2024-02-18 --end 2024-02-19
tidypptsdd.exe run --profile 二场 --locations batch1    指定站点和测定站/分组
tidypptsdd.exe run --out D:\csv --browser chrome       指定保存文件夹和浏览器
tidypptsdd.exe run --show-browser                      显示浏览器窗口
tidypptsdd.exe alerts --profile 一场                    删除系统关注并记入历史
```

日志写在 `%APPDATA%\tidypptsdd\last-run.log`；定时任务的日志在 `%APPDATA%\tidypptsdd\logs\任务名.log`。

## 开发

```
pip install -e ".[test,docs]"
pytest            # 包括用 tests/mock_site.py 模拟网站、真实浏览器的端到端测试
mkdocs serve      # 本地预览网站
pip install ".[exe]" && pyinstaller --noconfirm packaging/tidypptsdd.spec
```

每次推送到 main，GitHub Actions 会在 Windows 上打包 exe，用模拟网站分别以 Edge 和 Chrome 实际下载，
再建一个真实的定时任务运行一次，并上传 `tidypptsdd-windows.zip`；发布 Release 时自动附上这个 zip。
详见网站的[开发与发布](https://tony2015116.github.io/tidypptsdd-py/develop/)。

## 许可

CC BY-NC-ND 4.0，与 tidypptsdd 相同。
