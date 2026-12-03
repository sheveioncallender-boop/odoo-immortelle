{
    'name': 'Immortelle WooCommerce Bridge',
    'version': '19.0.0.3.0',
    'summary': 'Odoo-owned catalog mapping, website reservations and audited imports',
    'license': 'LGPL-3',
    'depends': ['sale_stock', 'sale_mrp', 'account'],
    'data': ['security/security.xml', 'security/ir.model.access.csv',
             'views/bridge_views.xml', 'data/cron.xml'],
    'installable': True,
    'application': True,
}
