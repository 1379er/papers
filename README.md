# paper-feed（云端版）

GitHub 每天定时抓取期刊新论文并发布成一个网址；手机直接用浏览器打开，
点 ☆ 选论文。不需要 Mac mini，不需要 Tailscale。

- **网址**：<https://1379er.github.io/papers/>
- **仓库**：<https://github.com/1379er/papers>（运行记录在 Actions 页面）
- 抓取在 GitHub 的服务器上进行（公开仓库免费、不限时长），每天 6 次，每次 2～3 分钟。
- **定时由 cron-job.org 负责**：它按时调用 GitHub 接口触发抓取（GitHub 自带的定时任务常常晚几十分钟甚至跳过，
  只留作备份）。详见下面「三、定时触发」。
- 你的标记（已选 / 已读 / 已下载）只存在手机的浏览器里，不会上传。

## 一、上线步骤（已完成；以后换账号或重建仓库时参考，约 10 分钟）

1. **注册 GitHub**：打开 github.com，点 Sign up 注册并登录。
2. **新建仓库**：右上角 `+` → New repository。
   - Repository name 填 `papers`
   - 选 **Public**
   - 其他不用改，点 Create repository。
3. **打开网页发布**：仓库页面 → Settings → 左侧 Pages →
   Build and deployment 下的 **Source 选 "GitHub Actions"**。
   （这一步要在上传文件之前做，否则第一次运行会失败。）
4. **上传文件**：
   - 在访达里打开本文件夹，按 `Cmd + Shift + .` 显示隐藏文件，会多出一个 `.github` 文件夹。
   - 回到仓库首页，点 "uploading an existing file"（或 Add file → Upload files）。
   - 把本文件夹里的**所有内容**（`.github`、`site`、`feeds.txt`、`fetch.py`、`README.md`）
     一起拖进网页，等上传完，点 Commit changes。
   - 如果 `.github` 拖不进去：Add file → Create new file，文件名填
     `.github/workflows/fetch.yml`，把本文件夹里那个同名文件的内容粘贴进去，Commit。
5. **等第一次抓取**：点仓库顶部的 Actions。上传后会自动开始一次名为 fetch 的运行，
   约 2 分钟后变成绿色对勾。如果没有自动开始：左侧点 fetch → Run workflow。
6. **手机打开**：Safari 打开 `https://你的用户名.github.io/papers/`
   → 分享按钮 → **添加到主屏幕**。以后从主屏幕图标进入。
7. **设置准时触发**：在 GitHub 生成一个 token，在 cron-job.org 建一个定时任务，
   照「三、定时触发」里的表格填写。（仓库名或用户名变了，表格里的 URL 也要跟着改。）

## 二、怎么用

顶部三个标签：**未读 / 已选 / 已处理**。

- **抓取新论文**（未读页）：把云端已经抓好的新论文取到手机上，一两秒完成。
  今天还没点过时按钮是红色，显示"今日未抓取"；点过后变蓝，显示云端抓取完成的时间和取出篇数。
- **未读**：按期刊读。感兴趣的点 ☆，读到底点"本刊看完"，自动跳到下一本。
- **已选**：你的清单。"复制清单"复制到剪贴板；下载完点"全部已下载"归档。
- **已处理**：分"已下载"和"已读"，误清掉的可以点 ☆ 找回。

## 三、定时触发（cron-job.org）

GitHub 自带的定时任务（`fetch.yml` 里的 `schedule`）不可靠：常晚几十分钟，有时整次跳过。
所以由 cron-job.org 准时调用 GitHub 接口来触发抓取，`schedule` 保留作备份
（两边同时触发也没关系：运行会排队，后一次没有新论文就不提交）。

**cron-job.org 上的任务设置**（cron-job.org 网站 → Cronjobs → 点开任务）：

| 位置 | 设置 |
| --- | --- |
| COMMON → URL | `https://api.github.com/repos/1379er/papers/actions/workflows/fetch.yml/dispatches` |
| COMMON → 时间 | 时区 `Asia/Shanghai`，每天 00:17、03:17、06:17、12:17、15:17、19:17 |
| ADVANCED → Request method | `POST` |
| ADVANCED → Headers | `Authorization: Bearer <GitHub token>`<br>`Accept: application/vnd.github+json`<br>`Content-Type: application/json`<br>`X-GitHub-Api-Version: 2022-11-28` |
| ADVANCED → Request body | `{"ref":"main"}` |
| NOTIFICATIONS | 打开：失败（连续 2 次）、失败后恢复、因失败过多被停用；Notify via 勾邮箱 |

**GitHub token**：GitHub → Settings → Developer settings → Fine-grained tokens 里那个给 cron-job 用的 token。
只授权 `papers` 一个仓库，权限只开 Actions（Read and write），不设过期时间。
token 只填在 cron-job.org 里，**不要**写进仓库。
如果删除或重新生成了 token，要把新的填回 cron-job.org 的 Authorization 里（`Bearer ` 后面有一个空格）。

**两边各管什么**：cron-job.org 只知道 GitHub 有没有收到触发请求（成功是 `204`）；
抓取和发布是否成功要看 GitHub Actions。所以两边的失败通知都要开：
GitHub → 右上角头像 → Settings → Notifications → Actions，勾选 Email 和 "Only notify for failed workflows"。

**改抓取时刻**：改 cron-job.org 上的时间即可；想让备份的 `schedule` 也跟着改，
就编辑 `fetch.yml` 里的 `cron`（那里写的是 UTC，北京时间减 8 小时）。

## 四、需要知道的

- **一定要从主屏幕图标打开**。只在 Safari 里用的话，超过 7 天不访问，苹果会清掉网页保存的数据。
- **标记只在这一台手机上**。换手机、删除主屏幕图标或清除网站数据，标记会丢。
  电脑上打开同一个网址看不到手机里的"已选"，取清单请用"复制清单"。
- **抓取时刻**：北京时间 00:17、03:17、06:17、12:17、15:17、19:17（由 cron-job.org 触发，见上一节）。
  同一时间只跑一个，后来的排队，不会互相冲突。
- **只保留最近 30 天**：云端和手机上都会自动清掉更早的论文（"已选"里没归档的不清）。
- **仓库是公开的**：别人知道网址的话能看到你订阅的期刊和论文列表，看不到你的标记。
- **增删期刊**：在 GitHub 网页上点开 `feeds.txt` → 铅笔图标编辑 → Commit，会立即自动抓一次。
  没有 RSS 的期刊写成 `crossref:<ISSN>`；同名的两行会合并成一本并自动去重
  （arXiv 就是用 RSS + 查询接口两个来源互为备份）。
- **看抓取是否正常**：未读页最下面的"各期刊抓取状态"；或仓库的 Actions 页面（红叉表示那次失败）。
- 如果仓库连续 60 天没有任何活动，GitHub 会停用这个 workflow（会发邮件通知），
  到 Actions 页面点一下重新启用即可。正常情况下不会发生：每次抓取都会提交一次数据。
- **抓取数据的提交**：运行期间如果你正好推送了改动，脚本会先合并你的改动再推送（最多试 3 次），
  不会因为推送冲突而失败。

## 五、网页没更新时怎么查

1. 打开仓库的 **Actions** 页面，看最近几次 fetch 运行：
   - **没有新的运行**：先看 cron-job.org 上这个任务的 **History**：
     - 有记录且是 `204`：GitHub 收到了，稍等或刷新 Actions 页面。
     - `401`：token 过期、被删或填错 → 在 GitHub 重新生成，填回 cron-job.org。
     - `403`：token 没有 Actions 写权限。`404`：URL 写错或 token 没授权这个仓库。
     - `422`：workflow 被停用了（见上面 60 天那条），或 `ref` 写错。
     - 没有记录：任务被停用了，在 cron-job.org 重新启用。
     临时补救：Actions 页面左侧点 fetch → **Run workflow** 手动跑一次。
   - **红叉**：点进去看是哪一步失败。
     - "抓取"失败：多半是某个期刊源出错，看日志里的报错，或先在 `feeds.txt` 里把它注释掉。
     - 只有 "deploy-pages" 失败：论文其实已经抓到并存进仓库，只是网页没发布。
       手动 Run workflow 一次即可（**不要**用 "Re-run failed jobs"，那会因为旧提交推送冲突而失败）。
2. 发布步骤已经内置重试：上传后先等 15 秒再发布，失败等 30 秒重试，再失败等 1 分钟最后试一次。
   这是因为刚上传的网页包有时要过几秒 GitHub 才查得到，会报 `No artifacts named "github-pages"`。
3. 手机上看到的还是旧内容：下拉刷新，或关掉主屏幕图标重新打开。

## 文件

| 文件 | 作用 |
| --- | --- |
| `feeds.txt` | 订阅源列表 |
| `fetch.py` | 抓取脚本（GitHub 定时运行） |
| `.github/workflows/fetch.yml` | 抓取 + 发布流程（由 cron-job.org 触发；自带的 `schedule` 作备份） |
| `site/index.html` | 手机页面 |
| `site/data/`、`state/` | 抓到的数据（自动生成，不要手动改） |
