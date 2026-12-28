/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        bg: '#0a0a0f',
        surface: '#13131a',
        border: '#1e1e2e',
        accent: '#6c63ff',
        'text-primary': '#e8e8f0',
        'text-secondary': '#6b6b80',
        'user-bubble': '#1a1a2e',
      },
      fontFamily: {
        sans: ['Inter', 'Heebo', 'sans-serif'],
        hebrew: ['Heebo', 'sans-serif'],
      },
    },
  },
  plugins: [],
}
