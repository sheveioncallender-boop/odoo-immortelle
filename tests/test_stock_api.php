<?php
define('ABSPATH', '/');
define('IMMORTELLE_ODOO_SHARED_SECRET', str_repeat('k',48));
require '/plugin/includes/class-imb-bridge.php';
$count=0;
function check($value,$message){global $count;if(!$value)throw new RuntimeException($message);$count++;}
class WP_Error {
    public function __construct(public $code,public $message,public $data){}
}
class WPDB {
    public $prefix='test_';
    public function prepare($q,...$args){return $q;}
    public function get_var($q){return 1;}
}
class Product {
    public $name='Keep my marketing title';public $sku='Keep my Woo SKU';public $writes=[];
    public function __construct(private $id,private $type,private $parent=0){}
    public function get_id(){return $this->id;}
    public function get_type(){return $this->type;}
    public function is_type($type){return $this->type===$type;}
    public function get_parent_id(){return $this->parent;}
    public function set_manage_stock($v){$this->writes['manage_stock']=$v;}
    public function set_backorders($v){$this->writes['backorders']=$v;}
    public function set_stock_quantity($v){$this->writes['quantity']=$v;}
    public function set_stock_status($v){$this->writes['status']=$v;}
    public function save(){global $fail_product;if(($fail_product??0)===$this->id)throw new RuntimeException('Simulated database failure');}
}
class WC_Product_Variable {public static function sync($id){}}
class Request {
    public function __construct(public $data,public $time=null,public $signature=null){}
    public function get_json_params(){return $this->data;}
    public function get_body(){return json_encode($this->data);}
    public function get_header($name){return $name==='x-imb-time'?$this->time:$this->signature;}
}
function get_option($key,$default=false){global $options;return $options[$key]??$default;}
function home_url($path = '/') { global $site_url; return ($site_url ?? 'https://immortellett.com') . '/'; }
function wp_get_environment_type() { global $environment; return $environment ?? 'production'; }
function synthetic_scope() { return ['site_url' => 'https://immortellett.com', 'odoo_url' => 'https://shop.immortellett.com', 'key' => 'immortelle', 'validation' => false]; }
function wp_parse_url($value) { return parse_url($value); }
function update_option($key,$value,$autoload=false){global $options;$options[$key]=$value;}
function wc_get_product($id){global $products;return $products[$id]??false;}
function wc_delete_product_transients($id){}
function reset_data(){
    global $wpdb,$options,$products,$fail_product;
    $fail_product=0;
    $wpdb=new WPDB();$options=['imb_settings'=>['enabled'=>1],'imb_connection_scope'=>synthetic_scope()];
    $products=[8184=>new Product(8184,'variation',2559),16583=>new Product(16583,'bundle')];
}
function payload(){return ['schema'=>2,'sequence'=>1,'generated_at'=>gmdate('Y-m-d\TH:i:s\Z'),
    'products'=>[['product_id'=>2559,'variation_id'=>8184,'odoo_product_id'=>7714,'approved'=>true,'quantity'=>2]],
    'bundles'=>[['product_id'=>16583,'approved'=>true,'quantity'=>1]]];}
reset_data();$result=IMB_Bridge::stock(new Request(payload()));
check(is_array($result)&&$result['updated']===2,'Stock and bundle applied');
check($products[8184]->writes['quantity']===2,'Quantity comes from Odoo');
check($products[8184]->name==='Keep my marketing title'&&$products[8184]->sku==='Keep my Woo SKU','Marketing name and SKU preserved');
check($options['imb_mapping'][8184]['odoo_id']===7714,'Permanent Odoo variant link retained');
check($options['imb_bundles'][16583]===true,'Approved bundle retained');
$changed=payload();$changed['products'][0]['quantity']=9;
$result=IMB_Bridge::stock(new Request($changed));
check(($result['duplicate']??false)&&$products[8184]->writes['quantity']===2,'Replayed sequence cannot overwrite stock');
reset_data();$changed=payload();$changed['products'][0]['name']='Wrong overwrite';
check(IMB_Bridge::stock(new Request($changed)) instanceof WP_Error&&$products[8184]->writes===[],'Unknown master fields rejected before mutation');
reset_data();$changed=payload();$changed['bundles'][0]['product_id']=999;
check(IMB_Bridge::stock(new Request($changed)) instanceof WP_Error&&$products[8184]->writes===[],'Entire stock batch validated before mutation');
reset_data();$changed=payload();$changed['products'][0]['product_id']=999;
check(IMB_Bridge::stock(new Request($changed)) instanceof WP_Error,'Wrong variation parent rejected');
reset_data();$changed=payload();$changed['products'][0]['quantity']=-1;
check(IMB_Bridge::stock(new Request($changed)) instanceof WP_Error,'Negative published stock rejected');
reset_data();$changed=payload();$changed['products'][0]['approved']=false;
IMB_Bridge::stock(new Request($changed));
check($products[8184]->writes['quantity']===0&&$products[8184]->writes['status']==='outofstock','Disabled mapping becomes unavailable');
reset_data();$changed=payload();$changed['generated_at']=gmdate('Y-m-d\TH:i:s\Z',time()-181);
check(IMB_Bridge::stock(new Request($changed)) instanceof WP_Error&&$products[8184]->writes===[],'Delayed stock cannot refresh stale-feed clock');
$request=new Request(payload(),(string)time());
$request->signature=hash_hmac('sha256',"POST\n/wp-json/immortelle-bridge/v1/stock\n".$request->time."\n".hash('sha256',$request->get_body()),IMMORTELLE_ODOO_SHARED_SECRET);
check(IMB_Bridge::authorize($request)===true,'Valid signed stock accepted');
$request->data['products'][0]['quantity']=900;
check(IMB_Bridge::authorize($request) instanceof WP_Error,'Tampered signed stock rejected');
$options['imb_commissioned']=true;$options['imb_settings']['enabled']=0;
check(IMB_Bridge::purchasable(true,$products[8184])===false,'Pausing an activated connection keeps ordering paused');
check(IMB_Bridge::native_stock(true,null)===false,'Pause does not re-enable independent Woo stock changes');
reset_data();
check(IMB_Bridge::native_stock(true,null)===false,'Activated native order/refund stock changes are suppressed, including historical orders');
$options['imb_settings']['enabled']=0;
check(IMB_Bridge::native_stock(true,null)===true,'Inactive never-commissioned draft preserves native Woo stock');
reset_data();$options['imb_stock_at']=time();$fail_product=16583;
$result=IMB_Bridge::stock(new Request(payload()));
check($result instanceof WP_Error&&$options['imb_stock_at']===0&&!isset($options['imb_stock_sequence']),'Partial product save failure leaves stock freshness invalid');
$fail_product=0;$result=IMB_Bridge::stock(new Request(payload()));
check(is_array($result)&&$options['imb_stock_sequence']===1&&$options['imb_stock_at']>0,'Complete retry repairs partial batch and restores freshness');
echo json_encode(['passed'=>$count,'php_version'=>PHP_VERSION]);
