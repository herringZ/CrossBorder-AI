import type { ThemeConfig } from 'antd';

/** Ant Design 主题：品牌主色沿用蓝色系，圆角适中，避免过度定制。 */
export const themeConfig: ThemeConfig = {
  token: {
    colorPrimary: '#1677ff',
    borderRadius: 8,
    fontSize: 14,
  },
  components: {
    Layout: {
      headerBg: '#ffffff',
      siderBg: '#001529',
    },
    Menu: {
      darkItemBg: '#001529',
    },
  },
};
