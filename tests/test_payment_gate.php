<?php
define('ABSPATH', '/');
require '/plugin/includes/class-imb-bridge.php';
$count=0;$notices=[];$options=[];
function check($value,$message){global $count;if(!$value)throw new RuntimeException($message);$count++;}
function get_option($key,$default=false){global $options;return $options[$key]??$default;}
function __($message,$domain){return $message;}
function wc_add_notice($message,$kind){global $notices;$notices[]=[$kind,$message];}
function wc_get_order($id){global $new;return $new;}
class WC_Order_Refund {}
class Order {
    public function __construct(private $created){}
    public function get_date_created(){return new DateTimeImmutable($this->created);}
    public function get_id(){return 100;}
    public function get_status(){return 'pending';}
}
class WPDB {
    public $prefix='test_';public $writes=0;
    public function prepare($q,...$args){return $q;}
    public function query($q){$this->writes++;return 1;}
}
$wpdb=new WPDB();
$old=new Order('2026-11-01T00:00:00Z');$new=new Order('2026-11-24T00:00:00Z');
IMB_Bridge::pay_order($old);
check(!$notices&&$wpdb->writes===0,'Uncommissioned draft does not interfere with existing payment flow');
$options=['imb_settings'=>['enabled'=>0,'cutover_at'=>'2026-11-23 00:00:00'],'imb_commissioned'=>true];
IMB_Bridge::pay_order($old);
check(count($notices)===1&&$notices[0][0]==='error'&&$wpdb->writes===0,'Historical order cannot bypass its reconciliation review through order-pay');
$notices=[];IMB_Bridge::pay_order($new);
check(count($notices)===1&&$notices[0][0]==='error','Paused bridge blocks payment retry with a Woo error notice');
check($wpdb->writes===1,'New managed retry is retained for later reconciliation');
echo json_encode(['passed'=>$count,'php_version'=>PHP_VERSION]);
