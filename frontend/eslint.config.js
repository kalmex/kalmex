import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import { defineConfig, globalIgnores } from 'eslint/config'

// Lint finds mistakes, not style: undefined names, unused code and hooks called in the wrong place.
export default defineConfig([
  globalIgnores(['dist', '.cache', 'test-results', 'playwright-report']),
  {
    files: ['**/*.{js,jsx,mjs}'],
    extends: [js.configs.recommended],
    plugins: { 'react-hooks': reactHooks },
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      globals: { ...globals.browser, ...globals.node, __WEB_BUILD__: 'readonly' },
      parserOptions: { ecmaFeatures: { jsx: true } },
    },
    rules: {
      // Without a JSX-aware plugin, a component or namespace used only as a tag looks unused.
      // Leftovers are warnings: they are worth cleaning and do not break the screen.
      'no-unused-vars': ['warn', { varsIgnorePattern: '^([A-Z_]|motion$)', argsIgnorePattern: '^_', caughtErrors: 'none' }],
      'react-hooks/exhaustive-deps': 'warn',
      'no-empty': ['error', { allowEmptyCatch: true }],
      'no-useless-escape': 'warn',
      'no-useless-assignment': 'warn',
      'preserve-caught-error': 'warn',
      'no-control-regex': 'off',   // inputs are checked for control characters on purpose
    },
  },
  {
    files: ['src/**/*.{js,jsx}'],
    rules: { 'react-hooks/rules-of-hooks': 'error' },
  },
  {
    // fakes and fixtures build odd objects on purpose
    files: ['**/*.test.mjs', '**/*.walk.mjs', 'e2e/**'],
    rules: { 'getter-return': 'off', 'no-setter-return': 'off', 'no-empty-pattern': 'off', 'no-irregular-whitespace': 'off' },
  },
])
