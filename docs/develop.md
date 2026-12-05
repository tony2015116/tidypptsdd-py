# 开发与发布

## 本地开发

```bash
git clone https://github.com/tony2015116/tidypptsdd-py
cd tidypptsdd-py
pip install -e ".[test,docs]"
pytest                 # 全部测试，含用模拟网站和真实浏览器的端到端测试
mkdocs serve           # 本地预览网站
python -m tidypptsdd   # 打开窗口
```

`tests/mock_site.py` 是一个模拟测定站网站的小服务器（用户 `test`，密码 `secret`），页面结构与真实网站相同。端到端测试默认用 Chrome，设 `TIDYPPTSDD_TEST_BROWSER=edge` 改用 Edge；没装该浏览器时跳过。

## 自动化（GitHub Actions）

| 工作流 | 触发 | 作用 |
|---|---|---|
| `tests.yml` | 推送、PR | Windows / Linux，Python 3.10 和 3.13，运行全部测试 |
| `docs.yml` | 推送到 main | 构建网站并发布到 `gh-pages` 分支 |
| `build-exe.yml` | 推送、PR、发布 Release | 在 Windows 上用 PyInstaller 打包；自检窗口，并用打包好的 exe 分别以 Edge 和 Chrome 从模拟网站下载；再建一个真实的定时任务、立即运行并检查结果；上传 `tidypptsdd-windows.zip`，发布 Release 时自动附到 Release 上 |

## 发布新版本

1. 修改 `src/tidypptsdd/_version.py` 的版本号，在 `docs/changelog.md` 写更新内容；
2. 推送到 main；
3. 在 GitHub 上新建 Release，tag 为 `v版本号`（例如 `v0.2.0`），exe 会自动构建并附上。

## 第一次设置（只需一次）

**网站**：Settings → Pages → Source 选 “Deploy from a branch”，分支选 `gh-pages`、`/ (root)`。`docs.yml` 第一次运行后才会有这个分支。

## 界面截图

文档里的截图用示例数据在 Windows 上生成：把改动推到 `ui-preview` 分支，`preview.yml` 运行 `packaging/preview/preview.py`，截图提交回这个分支的 `packaging/preview/shots/`。
