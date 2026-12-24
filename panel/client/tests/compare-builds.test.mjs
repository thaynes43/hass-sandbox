import assert from 'node:assert/strict'
import { test } from 'node:test'
import { outline } from '../scripts/compare-builds.mjs'

const file = (code) => outline(code).join('\n')

test('two scripts are the same program when only the names of their variables differ', () => {
  const script = file('import{An as n,Bn as r}from"./home.js";let t={n:1};export const x=(e)=>{let{a,b:i=2}=e;return n(t.n,a,i)+r(`${e}`)};export{t as y}')
  assert.equal(file('import{Bn,An}from"./home.js";let e={n:1};export const x=(t)=>{let{a:n,b:r=2}=t;return An(e.n,n,r)+Bn(`${t}`)};export{e as y}'), script)
  for (const [changed, what] of [
    ['import{An as r,Bn as n}from"./home.js";let t={n:1};export const x=(e)=>{let{a,b:i=2}=e;return n(t.n,a,i)+r(`${e}`)};export{t as y}', 'two imports have changed places'],
    ['import{An as n,Bn as r}from"./home.js";let t={n:1};export const x=(e)=>{let{a,b:i=2}=e;return n(t.n,i,a)+r(`${e}`)};export{t as y}', 'two variables have changed places'],
    ['import{An as n,Bn as r}from"./home.js";let t={r:1};export const x=(e)=>{let{a,b:i=2}=e;return n(t.n,a,i)+r(`${e}`)};export{t as y}', 'another property'],
    ['import{An as n,Bn as r}from"./home.js";let t={n:1};export const x=(e)=>{let{a,b:i=2}=e;return n(q.n,a,i)+r(`${e}`)};export{t as y}', 'a name that nothing declares'],
    ['import{An as n,Bn as r}from"./home.js";let t={n:1};export const x=(e)=>{let{a,b:i=2}=e;return n(t.n,a,i)+r(` ${e}`)};export{t as y}', 'another text'],
  ]) assert.notEqual(file(changed), script, what)
  const classes = 'class A{x(){return 1}}class B extends A{x(){return B}}new A;export{A as x,B as y}'
  assert.equal(file(classes.replaceAll('A', 'C')), file(classes))
  for (const [from, to] of [['new A', 'new B'], ['extends A', 'extends B'], ['A as x,B as y', 'B as x,A as y'], ['return B', 'return A']]) {
    assert.notEqual(file(classes.replace(from, to)), file(classes), to)
  }
})
