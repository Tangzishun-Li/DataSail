# DataSail 静态介绍页

从完整仓库直接打开 [index.html](index.html) 即可查看。首日实录演示核对四笔订单和追溯明细。次日实录演示更换文件、保留映射与汇总五笔新订单。两段视频各约 20 秒，点选才播放。关闭 JavaScript 后仍可使用原图、视频和文档链接。

## 素材和部署范围

- [site.css](site.css) 管理排版和窄屏布局，[site.js](site.js) 管理步骤切换、原图预览和复制启动命令。无需额外的包管理器或第三方脚本。
- 页面使用 [真实截图与录屏](../docs/showcase.md)、[首日订单](../examples/quickstart/store-orders.csv) 和 [次日订单](../examples/quickstart/store-orders-next.csv)。取景来自独立的演示环境。更新页面时请同时核对示例数字和图片。
- 只预览本地内容时可以直接打开文件。独立部署请只发布页面、样式、脚本和页面引用的公开素材，按相对路径放置或调整链接。不要把仓库根目录、运行目录或本地构建缓存直接对外提供。
- [早期 v1.2 介绍页](legacy-v1.2.html) 留作历史参考，现行构建入口以 [项目 README](../README.md) 为准。

这是一份静态页面源码。线上站点、域名配置和安装包发布另行管理。

## 打包介绍页和素材

在仓库根目录用 Python 3.12 运行 `python scripts/build_showcase.py`。默认写到 `.build.local/showcase-packs/`，也可以用 `--output-dir` 指定目录。只从公开页面与图册收集引用的素材。

- 解压 `DataSail-Showcase.zip`，直接打开 `index.html` 或将解压目录作为静态站点根目录。视频、原图和两天的订单可以离线打开。
- 解压 `DataSail-Media.zip`，从 `docs/showcase.md` 找到各个操作对应的 PNG、GIF 和 MP4。
- `SHA256SUMS-showcase.txt` 给出两个压缩包的校验值。
