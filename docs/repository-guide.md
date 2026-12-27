# DataSail 仓库指南

日常开发从 [`main`](https://github.com/Tangzishun-Li/DataSail/tree/main) 开始。按用户操作找代码看[开发指南](development.md)，判断功能是否仍在维护看[功能分区](feature-map.md)，规划中的改动看[翻新计划](renewal-plan.txt)。本次分支归档保留了历史源码和原有兼容入口。

## 怎样读两千多条记录

以归档时的 [`d9d20f9d`](https://github.com/Tangzishun-Li/DataSail/commit/d9d20f9d) 为准，`main` 的完整历史有 **2,219 条提交**，其中 890 条是合并提交。一次推送可以带入多个提交，不能据此推算推送次数。

只沿每次合并的[第一父提交](https://git-scm.com/docs/git-log)往回读，主线有 **592 条记录**，其中 403 条是合并提交。先看最近 20 条主线变更，找到感兴趣的提交后再用 `git show` 查看详情。

```sh
git log --first-parent --oneline -20 main
```

这个视图保留每次合并的入口，省去逐条翻阅支线提交的时间。旧历史和提交 SHA 原样保留，已有 PR、问题记录和版本链接仍能定位原提交。

## 已归档的九条分支

归档后远端活跃分支只保留 `main`。每条旧分支都在 [GitHub 标签页](https://github.com/Tangzishun-Li/DataSail/tags) 留下了指向原分支末次提交的 `archive/` 标签。**6 条已完全合入，3 条仍有独立提交。**

下表的未合入数按归档时各分支相对 `main` 单独统计。非零表示这些提交未出现在主线历史中，等效代码可能已通过其他提交进入主线。恢复前先看差异，避免重复合入。

| 原分支名与归档标签 | 原提交 SHA | 未合入数 |
| --- | --- | ---: |
| `data/t_3e715507-p5-integ-phase5-webhook`<br>[`archive/t_3e715507-p5-integ-phase5-webhook`](https://github.com/Tangzishun-Li/DataSail/tree/archive/t_3e715507-p5-integ-phase5-webhook) | [`dffb17b7`](https://github.com/Tangzishun-Li/DataSail/commit/dffb17b7dcefb73b8601b429e01ef398a50ee7b6) | 13 |
| `datasail/t_e9d5c886-android-app-blocked-keystore`<br>[`archive/t_e9d5c886-android-app-blocked-keystore`](https://github.com/Tangzishun-Li/DataSail/tree/archive/t_e9d5c886-android-app-blocked-keystore) | [`9bb2fac4`](https://github.com/Tangzishun-Li/DataSail/commit/9bb2fac45fd1840f48d0f90eee446b5e7fc6eed1) | 2 |
| `data/t_17f81e37-run65-next-phase10`<br>[`archive/t_17f81e37-run65-next-phase10`](https://github.com/Tangzishun-Li/DataSail/tree/archive/t_17f81e37-run65-next-phase10) | [`bfdf0d49`](https://github.com/Tangzishun-Li/DataSail/commit/bfdf0d496aa7992a6c3880a3d6f5c875194b0a96) | 1 |
| `data/t_1199f934-run59-a-transform-pivot-unpivot`<br>[`archive/t_1199f934-run59-a-transform-pivot-unpivot`](https://github.com/Tangzishun-Li/DataSail/tree/archive/t_1199f934-run59-a-transform-pivot-unpivot) | [`d29018df`](https://github.com/Tangzishun-Li/DataSail/commit/d29018df3ed480f619e292220b2f3ddb65ee9edc) | 0 |
| `data/t_1f989027-p9-integ-phase9`<br>[`archive/t_1f989027-p9-integ-phase9`](https://github.com/Tangzishun-Li/DataSail/tree/archive/t_1f989027-p9-integ-phase9) | [`a5ed691a`](https://github.com/Tangzishun-Li/DataSail/commit/a5ed691a330b1a1397997c5fb563476ea449ec46) | 0 |
| `data/t_ae2628c5-run59-b-expression-regex_extract-regex_r`<br>[`archive/t_ae2628c5-run59-b-expression-regex_extract-regex_r`](https://github.com/Tangzishun-Li/DataSail/tree/archive/t_ae2628c5-run59-b-expression-regex_extract-regex_r) | [`f0906599`](https://github.com/Tangzishun-Li/DataSail/commit/f0906599b64ae8298b213c1f0973bb232045c197) | 0 |
| `data/t_c3f7ce92-run59-d-schedule-per-schedule-success-ra`<br>[`archive/t_c3f7ce92-run59-d-schedule-per-schedule-success-ra`](https://github.com/Tangzishun-Li/DataSail/tree/archive/t_c3f7ce92-run59-d-schedule-per-schedule-success-ra) | [`8c7704a5`](https://github.com/Tangzishun-Li/DataSail/commit/8c7704a58d87c6980e35cc2978c4002f728c5960) | 0 |
| `data/t_d502058e-run40-e`<br>[`archive/t_d502058e-run40-e`](https://github.com/Tangzishun-Li/DataSail/tree/archive/t_d502058e-run40-e) | [`7624d45d`](https://github.com/Tangzishun-Li/DataSail/commit/7624d45d573b6059f560f685df0f803bf2a698f7) | 0 |
| `datasail/t_b8d4f8f6-orgspace-integ-final`<br>[`archive/t_b8d4f8f6-orgspace-integ-final`](https://github.com/Tangzishun-Li/DataSail/tree/archive/t_b8d4f8f6-orgspace-integ-final) | [`c795c432`](https://github.com/Tangzishun-Li/DataSail/commit/c795c432ec83a4ae14723c704f8fbb722f07ca20) | 0 |

### 恢复示例

要接着看 Webhook 分支的 13 条提交，在工作区干净时取回对应标签，再从该标签[新建并切换到本地分支](https://git-scm.com/docs/git-switch)。这两步不会合并到 `main`，也不会在远端重建旧分支。

```sh
git fetch origin tag archive/t_3e715507-p5-integ-phase5-webhook
git switch -c review/webhook archive/t_3e715507-p5-integ-phase5-webhook
```

## 后续怎样保持清晰

- **一个 PR 解决一个用户问题。** 用[贡献指南](../CONTRIBUTING.md)里的方式写明问题和变化，分支合入后及时清理。仍有独立工作的分支先保留提交引用。
- **按需合并零碎提交。** 同一问题的多次修正可以在合入时选择 [Squash and merge](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/configuring-commit-squashing-for-pull-requests)，让主线上留下一条能说明用户变化的提交。保留需要单独追溯的提交，本次未强制启用 squash。
- **自动删除分支仍未启用。** 如果后续统一采用短期分支，可考虑 [GitHub 合并后自动删除来源分支](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-the-automatic-deletion-of-branches)。本次没有调整仓库合并设置。
