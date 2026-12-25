import type { Reporter, TestCase, TestResult } from '@playwright/test/reporter'

/** Ends the run with one table row per flow: works or broken, and the error a person would see. */
export default class FlowTableReporter implements Reporter {
  private rows = new Map<string, string>()

  onTestEnd(test: TestCase, result: TestResult): void {
    if (result.status === 'skipped') return
    const error = (result.error?.message ?? result.status)
      .replace(/\u001b\[[0-9;]*m/g, '')
      .split('\n\nCall log:')[0]
      .replace(/\s+/g, ' ')
      .replaceAll('|', '\\|')
      .slice(0, 300)
    const works = result.status === test.expectedStatus
    this.rows.set(test.id, `| ${test.title} | ${works ? 'works' : 'broken'} | ${works ? '' : error} |`)
  }

  onEnd(): void {
    process.stdout.write(['', '| Flow | Result | Error |', '| --- | --- | --- |', ...this.rows.values(), '', ''].join('\n'))
  }
}
