/** @type {import('tailwindcss').Config} */
export default {
  content: [
    './index.html',
    './src/**/*.{js,jsx}',
  ],
  theme: {
    extend: {
      colors: {
        primary: '#1890ff',
        'primary-light': '#e6f7ff',
        'primary-hover': '#147ad5',
        success: '#52c41a',
        warning: '#f59f00',
        danger: '#f5222d',
        purple: '#9333ea',
        'purple-light': '#f3e8ff',
      },
    },
  },
  plugins: [],
}
