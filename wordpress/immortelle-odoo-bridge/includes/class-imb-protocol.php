<?php
defined('ABSPATH') || exit;

/** Pure protocol transformations; no database, product or payment writes. */
final class IMB_Protocol {
    public static function bundle_links(array $metadata): array {
        $keys = [];
        foreach ($metadata as $id => $entry) {
            $key = (string) ($entry['key'] ?? '');
            if ($key !== '') {
                if (isset($keys[$key])) { throw new RuntimeException('Duplicate bundle cart key'); }
                $keys[$key] = (int) $id;
            }
        }
        $result = [];
        foreach ($metadata as $id => $entry) {
            $parent_key = (string) ($entry['parent'] ?? '');
            $child_keys = $entry['children'] ?? [];
            if (!is_array($child_keys)) { throw new RuntimeException('Invalid bundle child keys'); }
            if ($parent_key !== '' && !isset($keys[$parent_key])) { throw new RuntimeException('Bundle parent key cannot be resolved'); }
            $children = [];
            foreach ($child_keys as $key) {
                if (!is_string($key) || !isset($keys[$key])) { throw new RuntimeException('Bundle child key cannot be resolved'); }
                $children[] = $keys[$key];
            }
            if (count($children) !== count(array_unique($children))) { throw new RuntimeException('Duplicate bundle child'); }
            $result[(int) $id] = ['bundle_parent' => $parent_key === '' ? 0 : $keys[$parent_key],
                                  'bundle_children' => $children];
        }
        foreach ($result as $id => $links) {
            if ($links['bundle_parent'] === $id || in_array($id, $links['bundle_children'], true)) {
                throw new RuntimeException('Self-referencing bundle');
            }
            if ($links['bundle_parent']) {
                $parent = $result[$links['bundle_parent']];
                if ($parent['bundle_parent'] || !in_array($id, $parent['bundle_children'], true) || $links['bundle_children']) {
                    throw new RuntimeException('Unbalanced or nested bundle links');
                }
            }
            foreach ($links['bundle_children'] as $child) {
                if ($result[$child]['bundle_parent'] !== $id) { throw new RuntimeException('Unbalanced bundle links'); }
            }
        }
        return $result;
    }
}
