# Yorix の 青龙面板

| APP        | 环境变量                   | 值                                                           |
| :--------- | :------------------------- | :----------------------------------------------------------- |
| 移动云盘   | `YDYP_CK`                  | `Basic <实际Token>#<手机号>`                                 |
| 天翼云盘   | `TY_ACCOUNTS`              | `<手机号>#<密码>`，多账号用 `&` 分隔：`手机号1#密码1&手机号2#密码2` |
| 酷狗音乐   | `kgck`                     | 格式：`Token#Userid` 抓完结果中搜索`token` 在URL里就能找到   |
| 夸克网盘   | `COOKIE_QUARK`             | 格式：`user=UserName;url=https://...` 示例：`user=Yorix;url=https://...` |
| 肖恩AI     | `SUPXH_ACCOUNTS`           | UserName_1#Password&UserName_2#Password                      |
| 库街区     | `KURO_ACCOUNTS`            | `用户名#token`，多账号用 `&` 分隔：`用户1#token1&用户2#token2`； |

## 环境需要

- Python 3：中国移动云盘、酷狗音乐、夸克网盘、库街区
  - 通用依赖：`requests`
  - 库街区 `Kuro.py` 另需 `pyyaml`
  - 百度网盘、夸克网盘、什么值得买
- Node.js ≥ 18：天翼云盘、肖恩AI
  - 天翼云盘 `189Cloud.js` 需 `cloud189-sdk`
  - 肖恩AI `肖恩AI.js` 无需第三方依赖
- 青龙面板安装：依赖管理 → Python 添加 `requests`、`pyyaml`；Node.js 添加 `cloud189-sdk`


## Other

| APP      | Github                                        |
| -------- | --------------------------------------------- |
| 库街区   | https://github.com/mxyooR/Kuro-autosignin     |
| 哔哩哔哩 | https://github.com/RayWangQvQ/BiliBiliToolPro |
