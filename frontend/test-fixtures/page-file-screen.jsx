import './page-file-screen.css'
import { webBuild } from '../src/lib/appVersion.js'

export default function Screen() { return <p className="later-screen" data-testid="screen">{webBuild}</p> }
