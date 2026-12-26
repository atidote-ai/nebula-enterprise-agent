/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      fontFamily: {
        sans: [
          '"Inter"',
          '"Noto Sans SC Variable"',
          '"PingFang SC"',
          '-apple-system',
          'BlinkMacSystemFont',
          'sans-serif',
        ],
      },
      colors: {
        obsidian: {
          DEFAULT: '#18181B',
          hover: '#27272A',
          soft: '#F4F4F5',
        },
        sidebar: '#F8F8F7',
      },
    },
  },
  plugins: [],
};
