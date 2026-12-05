# tidypptsdd-py：测定站 CSV 浏览器下载工具

把 R 包 [tidypptsdd](https://github.com/tony2015116/tidypptsdd) 的
`download_csv_auto()`（用 Chrome 或 Edge 下载 CSV）做成 Windows 桌面程序，
**不需要安装 R 或 Python**，电脑上有 Chrome 或 Edge 就行，也不用另外下载浏览器驱动。

网站：<https://tony2015116.github.io/tidypptsdd-py/>

## 使用

1. 在 [Releases](https://github.com/tony2015116/tidypptsdd-py/releases)（或 Actions 里 `build-exe` 的产物）下载 `tidypptsdd-windows.zip`，解压。
2. 双击 `tidypptsdd.exe`：
   - **① 站点账号**：在“站点”里起个名字（如“一场”），填网址、用户名、密码，点“保存站点”。可以存多套，下拉切换；每套可单独“记住密码”。
   - **② 下载内容**：栋号可写 `606, 607`、`601-610` 或 `210-205`，也可以写分组名。点“管理分组…”定义分组，例如 `batch1` = `101,102,103 210-205`，分组里也能引用别的分组。日期可用“昨天 / 前天 / 近7天”快捷按钮。
   - 选保存文件夹和 Edge / Chrome。
3. 点“开始下载”。程序会打开浏览器登录，在报表菜单里按文字找到“下载CSV数据”，逐个栋号、逐天下载，右侧显示进度和彩色日志。

文件的命名和分类与 R 包相同：

```
保存文件夹/
  NonEmptyCSVs/606/location606_2024-02-18data_2024-02-19download.csv
  EmptyCSVs/999/location999_2024-02-18data_2024-02-19download.csv
```

站点、分组和其他设置保存在 `%APPDATA%\tidypptsdd\config.json`。打开“记住密码”后，密码用 Windows 加密（DPAPI）保存，只有当前 Windows 用户能读取。

### 每天定时下载

可以建多个定时任务，每个任务用自己的站点和栋号/分组，点“所有定时任务…”查看和管理。

保存站点并勾选“记住密码”，填好名称和时间，点“添加定时”。任务建在 Windows 任务计划程序的 `tidypptsdd` 文件夹里，每天下载昨天的数据（电脑需开机并登录）。

### 命令行

```
tidypptsdd.exe run                                   按保存的设置下载昨天的数据
tidypptsdd.exe run --start 2024-02-18 --end 2024-02-19
tidypptsdd.exe run --profile 二场 --locations batch1   指定站点和栋号/分组
tidypptsdd.exe run --show-browser                    显示浏览器窗口
```

日志写在 `%APPDATA%\tidypptsdd\last-run.log`。

## 开发

```
pip install -e ".[test]"
pytest            # 包括用 tests/mock_site.py 模拟网站、真实浏览器的端到端测试
pip install ".[exe]" && pyinstaller --noconfirm packaging/tidypptsdd.spec
```

每次推送到 main，GitHub Actions（`.github/workflows/build-exe.yml`）会在 Windows 上打包 exe，
用模拟网站分别以 Edge 和 Chrome 实际下载一遍，并上传 `tidypptsdd-windows.zip`；发布 Release 时自动附上这个 zip。

## 许可

CC BY-NC-ND 4.0，与 tidypptsdd 相同。
