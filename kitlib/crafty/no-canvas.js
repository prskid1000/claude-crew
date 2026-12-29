// Preloaded (node --require) by check's test step when the canvas package has no native build: jsdom then loads without it.
const Module = require('module')
const resolve = Module._resolveFilename
Module._resolveFilename = function (request, ...rest) {
  if (request === 'canvas') {
    const e = new Error("Cannot find module 'canvas'")
    e.code = 'MODULE_NOT_FOUND'
    throw e
  }
  return resolve.call(this, request, ...rest)
}
