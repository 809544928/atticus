/*
 * @Author: huirubai
 * @Date: 2025-03-13 13:55:42
 * @Last Modified by: yangyi
 * @Last Modified time: 2025-08-08 16:34:41
 */

module.exports = {
    content: [
      './src/pages/**/*.{vue,js,ts,jsx,tsx}',
      './src/components/**/*.{vue,js,ts,jsx,tsx}'
    ],
    plugins: [],
    corePlugins: {
        preflight: false, // 暂时关掉预设的样式，解决button透明背景问题
    },
    // Add safety configurations to prevent CSS syntax errors
    theme: {
        extend: {},
    },
    // Ensure proper CSS variable handling
    future: {
        hoverOnlyWhenSupported: true,
    },
}
