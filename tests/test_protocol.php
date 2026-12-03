<?php
define('ABSPATH', '/');
require '/plugin/includes/class-imb-protocol.php';
$count = 0;
function check($value, $message) {
    global $count;
    if (!$value) { throw new RuntimeException($message); }
    $count++;
}
function rejects($callback, $message) {
    try { $callback(); } catch (RuntimeException $error) { check(true, $message); return; }
    throw new RuntimeException($message);
}
function example() {
    return [101 => ['key'=>'abc09parent','parent'=>'','children'=>['04afmist','09ffoil']],
            102 => ['key'=>'04afmist','parent'=>'abc09parent','children'=>[]],
            103 => ['key'=>'09ffoil','parent'=>'abc09parent','children'=>[]],
            104 => ['key'=>'','parent'=>'','children'=>[]]];
}
$links=IMB_Protocol::bundle_links(example());
check($links[101]['bundle_children']===[102,103], 'Text keys must resolve to actual order item IDs');
check($links[102]['bundle_parent']===101, 'Child parent must resolve by key');
check($links[104]===['bundle_parent'=>0,'bundle_children'=>[]], 'Standalone item remains standalone');
$data=example();$data[102]['key']='09ffoil';
rejects(fn()=>IMB_Protocol::bundle_links($data),'Duplicate keys rejected');
$data=example();unset($data[103]);
rejects(fn()=>IMB_Protocol::bundle_links($data),'Missing child rejected');
$data=example();$data[102]['parent']='missing';
rejects(fn()=>IMB_Protocol::bundle_links($data),'Missing parent rejected');
$data=example();$data[101]['children']=['04afmist'];
rejects(fn()=>IMB_Protocol::bundle_links($data),'Orphan child rejected');
$data=example();$data[101]['children']=['04afmist','04afmist','09ffoil'];
rejects(fn()=>IMB_Protocol::bundle_links($data),'Duplicate child rejected');
$data=example();$data[102]['children']=['09ffoil'];$data[103]['parent']='04afmist';
rejects(fn()=>IMB_Protocol::bundle_links($data),'Nested bundle rejected');
$data=example();$data[101]['children']=['abc09parent'];
rejects(fn()=>IMB_Protocol::bundle_links($data),'Self references rejected');
echo json_encode(['passed'=>$count,'php_version'=>PHP_VERSION]);
