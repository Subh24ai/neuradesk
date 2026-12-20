/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      fontFamily: { sans: ['"DM Sans"', 'system-ui', '-apple-system', 'sans-serif'] },
      colors: {
        // Text, from headings to small print. All pass 4.5:1 on white and on mist.
        ink: { DEFAULT: '#0F172A', soft: '#3B4760', mute: '#566178' },
        mist: { DEFAULT: '#F6F7FB', deep: '#E9ECF5' },
        line: { DEFAULT: '#E1E5EF', strong: '#8490A8' },
        // The brand: everything that can be pressed, and the line a request travels.
        brand: { 50: '#EEF2FF', 100: '#E0E7FF', 200: '#C7D2FE', 400: '#818CF8', 600: '#4F46E5', 700: '#4338CA', 800: '#3730A3', 900: '#1E1B4B' },
        // Solved, switched on, finished.
        done: { 50: '#ECFDF5', 200: '#A7F3D0', 600: '#047857', 700: '#046C4E' },
        // Only for things that wait for a person to act.
        brass: { 50: '#FFFBEB', 200: '#FDE4A0', 400: '#FBBF24', 500: '#D97706', 700: '#854D0E' },
        // A person from the support team has it.
        person: { 50: '#F0F9FF', 200: '#BAE6FD', 500: '#0369A1', 700: '#075985' },
        danger: { 50: '#FEF2F2', 200: '#FECACA', 600: '#DC2626', 700: '#B91C1C' },
      },
      boxShadow: {
        lift: '0 1px 2px rgba(30,27,75,.06), 0 16px 40px -16px rgba(49,46,129,.28)',
      },
    },
  },
  plugins: [],
}
