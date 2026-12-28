// The license files of the repository go into every web build, beside index.html
import { readFileSync } from 'node:fs'

export const licenseFiles = () => ({
  name: 'kalmex-license-files',
  generateBundle() {
    for (const fileName of ['LICENSE', 'NOTICE', 'THIRD-PARTY-LICENSES']) {
      this.emitFile({ type: 'asset', fileName, source: readFileSync(new URL('../' + fileName, import.meta.url)) })
    }
  },
})
