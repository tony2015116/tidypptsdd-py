# 与 R 版的关系

R 包 [tidypptsdd](https://github.com/tony2015116/tidypptsdd) 有两种下载方式：

| | R 函数 | 本程序 |
|---|---|---|
| 直接请求网站（不开浏览器） | `get_csv()`、`get_csv_auto()` | 无 |
| 用 Chrome 或 Edge 下载 | `download_csv_auto()` | ✓ |
| 每天定时 | `download_csv_schedule()` | “添加定时”，可以建多个 |

本程序移植的是 `download_csv_auto()`：

- 页面上的步骤相同：登录 → 报表菜单 → 按文字找到“下载CSV数据”（或“下载区域CSV数据”） → 填测定站编号和日期 → 下载；
- 文件的命名、`NonEmptyCSVs` / `EmptyCSVs` 分类和“空报表”的判断规则相同；
- 不同的是控制浏览器的方式：R 版用 WebDriver（需要 `connect_to_browser()` 下载并启动对应版本的驱动），本程序用 [Playwright](https://playwright.dev/python/) 直接控制已安装的 Chrome / Edge，不需要驱动，浏览器升级后也不用更新。

新增的功能：多套站点、测定站分组、反向范围（`210-205`）、窗口界面。
