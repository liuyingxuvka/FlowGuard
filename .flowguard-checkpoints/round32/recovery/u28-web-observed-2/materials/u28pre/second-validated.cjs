"use strict";
const fs=require("node:fs"), path=require("node:path"), assert=require("node:assert/strict")
const lib=path.resolve(process.env.S,'type-copy/node_modules/typescript/lib')
const ts=require(path.join(lib,'typescript.js'))
assert.equal(ts.version,"5.9.3")
const control=process.argv[2]==="--control"
const inputs=control ? [] : JSON.parse(fs.readFileSync(0,'utf8'))
const root=path.resolve(process.env.COPY)
const opts={noEmit:true,strict:true,strictNullChecks:true,noImplicitReturns:true,skipLibCheck:true,types:[],module:ts.ModuleKind.ESNext, moduleResolution:ts.ModuleResolutionKind.Bundler, target:ts.ScriptTarget.ES2022,jsx:ts.JsxEmit.Preserve}
const allowed=p=>{
  const a=path.resolve(p)
  if(!a.startsWith(root+path.sep) && !a.startsWith(lib+path.sep))return false
  if(!/\.(tsx?|json)$/i.test(a) || !fs.existsSync(a))return false
  return a===fs.realpathSync(a) && fs.statSync(a).isFile()
}
const host=ts.createCompilerHost(opts,true)
host.readFile=f=>allowed(f)?fs.readFileSync(f,'utf8'):undefined
host.fileExists=allowed
host.getCurrentDirectory=()=>root
host.writeFile=()=>{throw Error('write refused')}
const controlSource=[
'function bare(x: number) { if (x===1) return; return x }',
'function explicit(x: number) { if (x===2) return undefined; return true }',
'function missing(x: number) { if(x>0) return x }',
'function typed(x:number): number | undefined { return x }',
'function guarded(x:number) { if (x>0) return x; else throw Error() }',
'function nested(x:number){ const g=()=>{ return undefined };return x }',
'const arrow=(x:number)=> x>0',
'function optional(x:{n?:number}) {return x.n}',
'function nullOnly() {return null}',
'function fallback(x?:number) {return x??0}',
'function never(x:number):number {throw Error()}',
'function normal(x:number){ return x*2 }'
].join('\n')
const ctl=path.join(root,'__fake_samples.ts')
if(control) {
  const old=host.readFile
  host.readFile=f=>f===ctl?controlSource:old(f)
}
const targets=control?[ctl]:[...new Set(inputs.filter(x=>x.role==='sync').map(e=>path.join(root,e.file)))]
const program=ts.createProgram(targets,opts,host),checker=program.getTypeChecker()
const stats={},groups={}, reasons={}
function count(d,k){d[k]=(d[k]||0)+1}
function flags(t){return t.isUnion()?t.types.reduce((s,u)=>s|flags(u),0):t.flags}
for(const f of targets){
 const source=program.getSourceFile(f)
 assert(source)
 const issues=program.getSemanticDiagnostics(source)
 assert.equal(program.getSyntacticDiagnostics(source).length,0)
 function visit(node){
   if(ts.isFunctionLike(node)&&node.body){
    const selection=control? [(ts.isVariableDeclaration(node.parent)&&ts.isSourceFile(node.parent.parent.parent.parent))||ts.isFunctionDeclaration(node)?{prior:'test'}:null].filter(Boolean):
      inputs.filter(e=>e.role==="sync"&&path.join(root,e.file)===f&&e.body===node.body.getStart(source))
    if(selection.length){
     assert.equal(selection.length,1)
     const prior=selection[0].prior, local=new Set(), kind=t=>flags(t)
     const ret=kind(checker.getReturnTypeOfSignature(checker.getSignatureFromDeclaration(node)))
     if(ret&ts.TypeFlags.Undefined)local.add('type_allows_undefined')
     if(ret&ts.TypeFlags.Void)local.add('void')
     if(ts.isBlock(node.body)&&(node.flags&ts.NodeFlags.HasImplicitReturn))local.add("possible_fallthrough")
     let unresolved=false, n=0
     function expression(e){
       n++;
       const f=kind(checker.getTypeAtLocation(e))
       if(f&ts.TypeFlags.Undefined)local.add('value_may_be_undefined')
       if(f&ts.TypeFlags.Void)local.add('void_expression')
       if(f&(ts.TypeFlags.Any|ts.TypeFlags.Unknown|ts.TypeFlags.TypeParameter))unresolved=true
       if(ts.isIdentifier(e)&&e.text==='undefined')local.add('explicit')
     }
     function body(n){
       if(ts.isFunctionLike(n))return
       if(ts.isReturnStatement(n)){if(!n.expression)local.add('bare');else expression(n.expression);return}
       ts.forEachChild(n,body)
     }
     if(ts.isBlock(node.body))body(node.body);else expression(node.body)
     const errors=issues.filter(e=>e.start>=node.getStart(source)&&e.start<node.end)
     if(errors.some(e=>[2366,7030,2355].includes(e.code)))local.add("return_diagnostic")
     count(stats,'examined');count(stats,prior)
     if(unresolved)count(stats,'unresolved_expression_types')
     if(errors.length)count(stats,'function_with_type_diagnostics')
     if(local.size)count(stats,'with_static_indicator')
     for (const reason of local)count(reasons,reason)
     count(groups,Array.from(local).sort().join(',')||'none')
    }
   }
   ts.forEachChild(node,visit)
 }
 visit(source)
}
assert.equal(stats.examined,control?12:47)
if(control) {
 assert.equal(stats.with_static_indicator,5)
 for(const key of ['explicit','bare','possible_fallthrough','type_allows_undefined','value_may_be_undefined'])assert(reasons[key]>0)
}
console.log(JSON.stringify({control,typescript:ts.version, stats,groups,reasons}))

