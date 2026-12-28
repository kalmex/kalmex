import { Component } from 'react'
import { Button, Cluster, Hint } from '@kalmex/ui/react'

/** What stands beside the chat (cards, steps, running work). When one of its parts fails, the chat itself stays, and the place says that
 *  something is missing there: a card that waits for a yes must never just be gone. */
export class Beside extends Component {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  componentDidCatch(error) { console.error('beside the chat:', error) }
  render() {
    const { t, children } = this.props
    if (!this.state.failed) return children
    return <div role="alert" data-testid="chat2-beside-failed"><Cluster><Hint>{t('hud.chat2.besideFailed')}</Hint>
      <Button compact variant="secondary" onClick={() => this.setState({ failed: false })}>{t('hud.chat2.besideAgain')}</Button></Cluster></div>
  }
}
