#!/usr/bin/env node
/**
 * cron: 0 3 * * *
 * name: 天翼云盘
 * new Env('天翼云盘')
 *
 * 天翼云盘自动签到（单文件版，已移除全部推送功能）
 *
 * 安装依赖：npm install cloud189-sdk
 * 配置（仅从环境变量读取，不读取 .env 文件）：
 *   TY_ACCOUNTS=<手机号>#<密码>  或  <手机号1>#<密码1>&<手机号2>#<密码2>
 * 可选：CLOUD189_VERBOSE=1 开启 SDK 调试日志
 * 运行：node 189Cloud.js
 */

const path = require("path");
const { CloudClient, FileTokenStore, logger: sdkLogger } = require("cloud189-sdk");

const TOKEN_DIR = path.join(__dirname, ".token");

// 解析 TY_ACCOUNTS：<手机号>#<密码> 或 <手机号>#<密码>&<手机号>#<密码>
// 密码中如含 # 会原样保留（按第一个 # 分割）
function loadAccounts() {
  const accounts = [];
  const raw = process.env.TY_ACCOUNTS || "";
  for (const item of raw.split("&")) {
    const sep = item.indexOf("#");
    if (sep === -1) continue;
    const userName = item.slice(0, sep).trim();
    const password = item.slice(sep + 1);
    if (userName && password) {
      accounts.push({ userName, password });
    }
  }
  return accounts;
}

const mask = (s, start, end) => s.split("").fill("*", start, end).join("");

function createLogger(user) {
  const userInfo = mask(user, 3, 7);
  const write = (level, args) => {
    const text = args
      .map((arg) => (arg instanceof Error ? arg.stack || arg.message : String(arg)))
      .join(" ");
    const line = `[${new Date().toISOString()}] [${level}] [${userInfo}] ${text}`;
    if (level === "ERROR") console.error(line);
    else console.log(line);
  };
  return {
    info: (...args) => write("INFO", args),
    error: (...args) => write("ERROR", args),
  };
}

const formatDelta = (bytes) => (bytes / 1024 / 1024).toFixed(2);
const formatTotal = (bytes) => (bytes / 1024 / 1024 / 1024).toFixed(2);

// 个人任务签到
async function doUserTask(cloudClient, logger) {
  const result = await cloudClient.userSign();
  const netdiskBonus = result.isSign ? 0 : result.netdiskBonus;
  logger.info(`个人签到任务: 获得 ${netdiskBonus}M 空间`);
}

async function run(account, userSizeInfoMap) {
  const { userName, password } = account;
  if (!userName || !password) return;
  const logger = createLogger(userName);
  const before = Date.now();
  logger.info("开始执行");
  try {
    const cloudClient = new CloudClient({
      username: userName,
      password,
      token: new FileTokenStore(path.join(TOKEN_DIR, `${userName}.json`)),
    });
    const beforeUserSizeInfo = await cloudClient.getUserSizeInfo();
    userSizeInfoMap.set(userName, {
      cloudClient,
      userSizeInfo: beforeUserSizeInfo,
      logger,
    });
    await doUserTask(cloudClient, logger);
  } catch (e) {
    if (e.response) {
      logger.error(`请求失败: ${e.response.statusCode}, ${e.response.body}`);
    } else {
      logger.error(e && e.stack ? e.stack : String(e));
    }
    if (e.code === "ECONNRESET" || e.code === "ETIMEDOUT") {
      logger.error("请求超时");
      throw e;
    }
  } finally {
    logger.info(`执行完毕, 耗时 ${((Date.now() - before) / 1000).toFixed(2)} 秒`);
  }
}

async function main() {
  sdkLogger.configure({
    isDebugEnabled: process.env.CLOUD189_VERBOSE === "1",
  });

  const accounts = loadAccounts();
  if (!accounts.length) {
    console.error(
      "未读取到账号，请设置环境变量 TY_ACCOUNTS=<手机号>#<密码>（多个账号用 & 分隔）"
    );
    process.exitCode = 1;
    return;
  }

  // 用于统计实际容量变化
  const userSizeInfoMap = new Map();
  for (const account of accounts) {
    await run(account, userSizeInfoMap);
  }

  // 数据汇总
  for (const [
    ,
    { cloudClient, userSizeInfo, logger },
  ] of userSizeInfoMap) {
    try {
      const afterUserSizeInfo = await cloudClient.getUserSizeInfo();
      const personalDelta =
        afterUserSizeInfo.cloudCapacityInfo.totalSize -
        userSizeInfo.cloudCapacityInfo.totalSize;
      const familyDelta =
        afterUserSizeInfo.familyCapacityInfo.totalSize -
        userSizeInfo.familyCapacityInfo.totalSize;
      logger.info(
        `个人容量：⬆️  ${formatDelta(personalDelta)}M/${formatTotal(
          afterUserSizeInfo.cloudCapacityInfo.totalSize
        )}G`,
        `家庭容量：⬆️  ${formatDelta(familyDelta)}M/${formatTotal(
          afterUserSizeInfo.familyCapacityInfo.totalSize
        )}G`
      );
    } catch (e) {
      logger.error(`容量统计失败: ${e && e.message ? e.message : String(e)}`);
    }
  }
}

main().catch((e) => {
  console.error("签到任务异常退出:", e && e.stack ? e.stack : String(e));
  process.exitCode = 1;
});
