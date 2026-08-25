const { getDefaultConfig, mergeConfig } = require('@react-native/metro-config');
const fs = require('fs');

/**
 * Metro configuration
 * https://reactnative.dev/docs/metro
 *
 * @type {import('@react-native/metro-config').MetroConfig}
 */
// Windows 下从 subst 盘符（如 X: -> 深层 worktree 目录）启动构建时，node 会把
// 依赖解析到真实路径（D:\...），与 projectRoot 的盘符路径不一致，Metro 报
// "Failed to get the SHA-1 for ... not watched"。统一取 realpath 保证同根。
const config = {
  projectRoot: fs.realpathSync(__dirname),
};

module.exports = mergeConfig(getDefaultConfig(__dirname), config);
