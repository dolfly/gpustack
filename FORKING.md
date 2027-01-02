# Fork 分支与发布约定（dolfly/gpustack）

本文件记录 `dolfly/gpustack`（fork 自 `gpustack/gpustack`）的分支分工、上游同步与 `-fix.N` 发版口径。在本 fork 做任何改动前先读本文件；与上游 `gpustack/gpustack` 相关的行为以本文件为准。

## 分支分工

| 分支 | 职责 | 规则 |
| --- | --- | --- |
| `main` | 上游镜像 | 只接收 `gpustack/gpustack` 的上游同步；**永不**提交 fork 自有改动，**永不**直推、**永不** force |
| `dev` | fix + release 线 | 所有 fork 自有修复与发版都落 `dev`；release tag 从 `dev` 相关提交打 |

## CI 触发覆盖（dev 线）

fork 的 `dev` 线默认不认上游工作流的触发分支（上游 `pr.yml` / `ci.yml` 只认 `main` / `v*-dev`），导致以 `dev` 为 base 的 PR 没有任何 checks。已在下游 fork 的 `.github/workflows/pr.yml` 与 `ci.yml` 中把 `dev` 加入触发分支：

- `pr.yml`（PR Checking）：`pull_request.branches` 增加 `dev` → 以 `dev` 为 base 的 PR 跑 lint/test/build/guardrails。
- `ci.yml`（CI lint/test/build）：`push.branches` 增加 `dev` → `dev` 线提交/合入跑 lint/test。
- `fork-release.yaml` 触发保持不变（push `dev` 自测 + `v*-fix.*` tag 发布 + `workflow_dispatch`）。
- 上游 `main` / `v*-dev` 的触发行为不变；这些改动只落在 fork 的 `dev`，不随上游同步回 `main`。

## 上游同步（`main` 对齐上游）

本 fork 的 `main` 与上游 `gpustack/gpustack` 的 `main` / `v*-dev` 维护分支的对齐方式：

1. 定期把上游 `main`（以及需要跟的 `v*-dev` 维护分支）拉取到本 fork。
2. `git fetch upstream` 后，把本 fork 的 `main` **快进（fast-forward）** 到上游 `main` HEAD，保持 `main` 始终是「纯上游镜像」。
3. 对齐时**记录上游 commit sha**，便于追溯本 fork `main` 对应上游哪个提交（写到 `UPSTREAM_SYNC.md` 或本文件的变更说明里）。

示例：

```bash
# 首次：添加上游 remote（已存在则跳过）
git remote add upstream https://github.com/gpustack/gpustack.git
git fetch upstream

# 记录本次对齐的上游 HEAD
UPSTREAM_SHA=$(git rev-parse upstream/main)
echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) upstream/main -> ${UPSTREAM_SHA}" >> UPSTREAM_SYNC.md

# 快进 fork main（只做 fast-forward，不产生 fork 提交）
git push origin upstream/main:main
```

> 注意：`main` 上永远不出现 fork 自有 commit。如果快进失败（出现分叉），说明有人误推了 `main`，应先排查；不要用 merge 或 `--force` 硬对齐。

## 版本口径

- 版本号 = `v<上游版本>-fix.N`，例如 `v2.3.1-fix.1`、`v2.3.1-fix.2`。
- `N` 每次 fork 自有发版递增（同一上游版本上的第 N 次 fork 发版）。
- 镜像 tag 与 release tag 一致：`ghcr.io/dolfly/gpustack:<tag>`。
- 首个版本：`v2.3.1-fix.1`（流水线验证版，镜像内容 ≡ 上游 `v2.3.1`，不含 fork 代码改动）。

> **构建版本钉扎**：`-fix.N` 不是合法 PEP 440 版本号，且上游 UI 资源站没有 `-fix.N` 对应的 UI 归档。因此发布流水线会把**构建版本钉扎到上游基版本**（`v2.3.1-fix.1` → 构建 `VERSION=v2.3.1`），使产物代码 / UI / 版本号都与上游基版本一致；`-fix.N` 只体现在 git tag 与镜像 tag 上。`pack/Dockerfile` 新增的 `ARG VERSION` 在未传时为 no-op（上游构建行为不变）。

## 发版流程（顺序固定）

1. fix 合入 `dev`。
2. 打 `-fix.N` tag（N 递增）。
3. CI（`.github/workflows/fork-release.yaml`）构建并推镜像 `ghcr.io/dolfly/gpustack:<tag>`。
4. 用新 tag/digest 更新部署并留回滚点。

四步齐了才算交付，任一步没做就不算完成。部署只认镜像产物，禁止在目标机器上从源码构建部署。

## 上游 pack.yaml 不动

上游 `.github/workflows/pack.yaml` 保持原样（推 Docker Hub `gpustack` 命名空间，只认 `main` / `v*-dev` / `v*.*.*`）。fork 专用流水线是新增的 `.github/workflows/fork-release.yaml`：

- 门控 `github.repository != 'gpustack/gpustack'`（在上游仓库里是 no-op）。
- 触发：push `dev`（自测，tag 为 `dev`）、push `v*-fix.*` tag（正式发布，tag 为 tag 名）、`workflow_dispatch`。
- 只构建 linux/amd64（CT131 是 x86_64，不做多架构）。
- 复用 `pack/Dockerfile`（不在 workflow 里另写 Dockerfile），推 `ghcr.io/dolfly/gpustack:<tag>`。
