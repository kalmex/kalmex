/** The time limit of one test, in milliseconds. It ends a test that hangs, it does not measure speed: on a slow machine
 *  tools/check.py says how many times longer the same work may take (KALMEX_SLOWER). */
export const limit = ms => ms * (Number(process.env.KALMEX_SLOWER) || 1)
