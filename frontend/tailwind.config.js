/** @type {import('tailwindcss').Config} */
const withAlpha = (variable) => `rgb(var(${variable}) / <alpha-value>)`;

export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        background: withAlpha('--exl-background'),
        surface: {
          DEFAULT: withAlpha('--exl-surface'),
          muted: withAlpha('--exl-surface-muted'),
          raised: withAlpha('--exl-surface-raised'),
        },
        foreground: withAlpha('--exl-foreground'),
        muted: {
          DEFAULT: withAlpha('--exl-surface-muted'),
          foreground: withAlpha('--exl-muted-foreground'),
        },
        subtle: withAlpha('--exl-subtle-foreground'),
        border: withAlpha('--exl-border'),
        'border-strong': withAlpha('--exl-border-strong'),
        ring: withAlpha('--exl-ring'),
        primary: {
          DEFAULT: withAlpha('--exl-primary'),
          hover: withAlpha('--exl-primary-hover'),
          soft: withAlpha('--exl-primary-soft'),
          foreground: withAlpha('--exl-primary-foreground'),
        },
        accent: {
          DEFAULT: withAlpha('--exl-accent'),
          soft: withAlpha('--exl-accent-soft'),
          foreground: withAlpha('--exl-accent-foreground'),
        },
        risk: {
          low: withAlpha('--exl-risk-low'),
          medium: withAlpha('--exl-risk-medium'),
          high: withAlpha('--exl-risk-high'),
          critical: withAlpha('--exl-risk-critical'),
        },
        chart: {
          1: withAlpha('--exl-chart-1'),
          2: withAlpha('--exl-chart-2'),
          3: withAlpha('--exl-chart-3'),
          4: withAlpha('--exl-chart-4'),
          5: withAlpha('--exl-chart-5'),
          6: withAlpha('--exl-chart-6'),
          7: withAlpha('--exl-chart-7'),
          8: withAlpha('--exl-chart-8'),
          grid: withAlpha('--exl-chart-grid'),
          axis: withAlpha('--exl-chart-axis'),
        },
      },
      fontFamily: {
        sans: [
          'system-ui',
          '-apple-system',
          'Segoe UI',
          'Roboto',
          'Helvetica Neue',
          'Arial',
          'sans-serif',
        ],
        mono: ['ui-monospace', 'SFMono-Regular', 'Menlo', 'Consolas', 'monospace'],
      },
      fontSize: {
        '2xs': ['0.6875rem', { lineHeight: '1rem' }],
      },
      borderRadius: {
        sm: '0.25rem',
        DEFAULT: '0.375rem',
        md: '0.5rem',
        lg: '0.625rem',
        xl: '0.875rem',
      },
      boxShadow: {
        card: '0 1px 2px 0 rgb(15 23 42 / 0.04), 0 1px 3px 0 rgb(15 23 42 / 0.06)',
        raised: '0 4px 12px -2px rgb(15 23 42 / 0.10), 0 2px 6px -2px rgb(15 23 42 / 0.06)',
        overlay: '0 16px 48px -12px rgb(15 23 42 / 0.28)',
      },
      keyframes: {
        'fade-in': {
          from: { opacity: '0' },
          to: { opacity: '1' },
        },
        'slide-up': {
          from: { opacity: '0', transform: 'translateY(6px)' },
          to: { opacity: '1', transform: 'translateY(0)' },
        },
        'slide-in-right': {
          from: { opacity: '0', transform: 'translateX(12px)' },
          to: { opacity: '1', transform: 'translateX(0)' },
        },
        shimmer: {
          '100%': { transform: 'translateX(100%)' },
        },
      },
      animation: {
        'fade-in': 'fade-in 160ms ease-out',
        'slide-up': 'slide-up 180ms ease-out',
        'slide-in-right': 'slide-in-right 200ms ease-out',
      },
    },
  },
  plugins: [],
};
