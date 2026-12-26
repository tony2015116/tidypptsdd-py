# tidypptsdd

**测定站 CSV 自动下载。** 用电脑上已经装好的 Chrome 或 Edge 登录种猪性能测定站网站，打开“下载CSV数据”（或“下载区域CSV数据”）报表，按测定站、按天把 CSV 下载下来，并按“有数据 / 无数据”分好文件夹。

- 不用装 R 或 Python，下载解压后双击 `tidypptsdd.exe`；
- 可以保存多套网址和账号（一场、二场……），下拉切换；
- 测定站可以定义成分组，例如 `batch1` = `101,102,103 210-205`；
- 可以建多个每天定时下载的任务，每个任务用自己的站点和分组。

![桌面程序](assets/img/main-window.png)

## 三种用法

<div class="grid cards" markdown>

- **桌面程序**：Windows 上下载解压后双击 `tidypptsdd.exe`，填好后点“开始下载”。[说明](app.md)
- **每天定时**：在窗口里点“添加定时”，Windows 任务计划程序每天自动下载；可以建多个。[说明](schedule.md)
- **命令行**：`tidypptsdd.exe run --profile 一场 --locations batch1`，适合放进其他脚本。[说明](cli.md)

</div>

## 安装

=== "桌面程序（Windows）"

    从 [Releases](https://github.com/tony2015116/tidypptsdd-py/releases) 下载 `tidypptsdd-windows.zip`，解压到任意文件夹（例如 `D:\tidypptsdd`），双击 `tidypptsdd.exe`。电脑上需要有 Chrome 或 Edge（Windows 10/11 自带 Edge）。

=== "Python"

    ```bash
    pip install "git+https://github.com/tony2015116/tidypptsdd-py"
    tidypptsdd            # 打开窗口
    ```

    需要 Python 3.10 或更新版本。依赖只有 Playwright（备用）和 sv-ttk（界面主题）。

## 与 R 版的关系

这是 R 包 [tidypptsdd](https://github.com/tony2015116/tidypptsdd) 中 `download_csv_auto()`（用 Chrome 或 Edge 下载）的 Python 版本，页面上的操作步骤和文件的命名、分类都与 R 版相同。详见[与 R 版的关系](r.md)。
