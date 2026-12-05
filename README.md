# tidypptsdd-py：测定站 CSV 浏览器下载工具

把 R 包 [tidypptsdd](https://github.com/tony2015116/tidypptsdd) 的
`download_csv_auto()`（用 Chrome 或 Edge 下载 CSV）做成 Windows 桌面程序，
**不需要安装 R 或 Python**，电脑上有 Chrome 或 Edge 就行，也不用另外下载浏览器驱动。

## 使用

1. 在 [Releases](https://github.com/tony2015116/tidypptsdd-py/releases)（或 Actions 里 `build-exe` 的产物）下载 `tidypptsdd-windows.zip`，解压。
2. 双击 `tidypptsdd.exe`，填写：
   - 网址（例如 `http://192.168.1.10`）、用户名、密码；
   - 栋号：`606, 607` 或 `601-610`；
   - 日期：开始和结束日期（`YYYY-MM-DD`），逐天下载，默认昨天；
   - 保存文件夹，选 Edge 或 Chrome。
3. 点“开始下载”。程序会打开浏览器登录，在报表菜单里按文字找到“下载CSV数据”，逐个栋号、逐天下载。

文件的命名和分类与 R 包相同：

```
保存文件夹/
  NonEmptyCSVs/606/location606_2024-02-18data_2024-02-19download.csv
  EmptyCSVs/999/location999_2024-02-18data_2024-02-19download.csv
```

除密码外的设置会记住。勾选“记住密码”后，密码用 Windows 加密（DPAPI）保存在本机，只有当前 Windows 用户能读取。

### 每天定时下载

勾选“记住密码”，填好时间，点“设为每天定时”，Windows 计划任务会每天在这个时间下载昨天的数据（任务名 `tidypptsdd_download`，电脑需开机并登录）。点“查看上次定时日志”可以看结果。

### 命令行

```
tidypptsdd.exe run                                   按保存的设置下载昨天的数据
tidypptsdd.exe run --start 2024-02-18 --end 2024-02-19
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
