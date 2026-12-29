# DataSail 静态介绍页

用浏览器打开完整仓库中的 [index.html](index.html)。点「苹果」展开两笔明细，改销量后查看金额和占比，切到次日看五笔新订单。可导出当天的全部分组汇总。演示数据只在当前页面计算，重置只恢复选中的一天。

在「库存预警」里按门店筛选，拖动补货线并导出补货单，或切换到 16 秒操作实录。首日导入和次日换表各约 22 秒，原表定位约 19 秒，点选才播放。点 **产品文档**，在[图文指南](../frontend/public/guide/index.html)里切换排序、练习批量修正、对照节点的输入和输出。关闭 JavaScript 后仍能浏览静态正文、原图和视频。

## 素材和部署范围

- [site.css](site.css) 管理排版和窄屏布局，[site.js](site.js) 管理订单计算、导出、步骤切换、原图预览和复制启动命令。无需额外的包管理器或第三方脚本。
- 页面使用[真实截图与录屏](../docs/showcase.md)、[首日订单](../examples/quickstart/store-orders.csv)、[次日订单](../examples/quickstart/store-orders-next.csv)、[零销量订单](../examples/quickstart/store-orders-zero.csv)和[多处异常订单](../examples/quickstart/store-orders-issues.csv)。介绍页和指南共用[库存交互演示](../frontend/public/guide/stock.js)，应与[库存样表](../examples/quickstart/store-inventory.csv)保持一致。示例文件变动时，请同步核对页面中的数据、指南练习和图片。
- 只预览本地内容时可以直接打开文件。独立部署请只发布页面、样式、脚本和页面引用的公开素材，按相对路径放置或调整链接。不要把仓库根目录、运行目录或本地构建缓存直接对外提供。
- [早期 v1.2 介绍页](legacy-v1.2.html) 留作历史参考，现行构建入口以 [项目 README](../README.md) 为准。

这是一份静态页面源码。线上站点、域名配置和安装包发布另行管理。

## 打包介绍页和素材

在仓库根目录用 Python 3.12 运行 `python scripts/build_showcase.py`。默认写到 `.build.local/showcase-packs/`，也可以用 `--output-dir` 指定目录。只从公开页面与图册收集引用的素材。

- 解压 `DataSail-Showcase.zip`，直接打开 `index.html` 或将解压目录作为静态站点根目录。站点包含四段实录、五份样表及 `guide/` 下的完整指南。
- 解压 `DataSail-Guide.zip`，打开 `index.html` 离线查文档。全文搜索、交互练习、深色模式和样表下载都在本地运行。
- 解压 `DataSail-Media.zip`，从 `docs/showcase.md` 找到各个操作对应的 PNG、GIF 和 MP4，另含示例及离线指南。
- `SHA256SUMS-showcase.txt` 给出三个压缩包的校验值。
