import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import parser from 'php-parser';
import { PHP, loadPHPRuntime } from '@php-wasm/universal';
import { getPHPLoaderModule } from '@php-wasm/node-8-3';

const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const plugin=path.join(root,'wordpress/immortelle-odoo-bridge');
const engine=new parser.Engine({parser:{version:'8.3',suppressErrors:false}});
const php=new PHP(await loadPHPRuntime(await getPHPLoaderModule()));
php.mkdir('/plugin');php.mkdir('/plugin/includes');
let parsed=0;
function visit(folder){
 for(const entry of fs.readdirSync(folder,{withFileTypes:true})){
  const filename=path.join(folder,entry.name);
  if(entry.isDirectory()){visit(filename);continue;}
  if(!filename.endsWith('.php'))continue;
  const source=fs.readFileSync(filename,'utf8');
  engine.parseCode(source,filename);parsed++;
  php.writeFile('/plugin/'+path.relative(plugin,filename),source);
 }
}
visit(plugin);
const reports={};
for(const name of ['test_protocol.php','test_stock_api.php','test_payment_gate.php','test_order_queue.php','test_validation_scope.php','test_admin_setup.php']){
 const tests=fs.readFileSync(path.join(root,'tests',name),'utf8');
 engine.parseCode(tests,name);
 const result=await php.runStream({code:tests});
 const stdout=await result.stdoutText;
 const stderr=await result.stderrText;
 const exitCode=await result.exitCode;
 if(exitCode || stderr){throw new Error(`PHP tests failed: ${stdout}\n${stderr}`);}
 reports[name]=JSON.parse(stdout);
}
console.log(JSON.stringify({php_sources_parsed:parsed,tests:reports},null,2));
php.exit();
