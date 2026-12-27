<?php
// Files for the seed: generated contents and the ways to put them into Moodle's file areas.

defined('MOODLE_INTERNAL') || die();

/** A valid one page PDF that shows $text (ASCII, no parentheses). */
function sample_pdf(string $text): string {
    $page = "BT /F1 24 Tf 72 720 Td ({$text}) Tj ET";
    $objects = [
        '<< /Type /Catalog /Pages 2 0 R >>',
        '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R'
            . ' /Resources << /Font << /F1 5 0 R >> >> >>',
        '<< /Length ' . strlen($page) . " >>\nstream\n{$page}\nendstream",
        '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ];
    $pdf = "%PDF-1.4\n";
    $xref = "xref\n0 6\n0000000000 65535 f \n";
    foreach ($objects as $index => $object) {
        $xref .= sprintf("%010d 00000 n \n", strlen($pdf));
        $pdf .= ($index + 1) . " 0 obj\n{$object}\nendobj\n";
    }
    return $pdf . $xref . "trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n" . strlen($pdf) . "\n%%EOF\n";
}

/** A 320 x 180 PNG in a color derived from $text, with $text on it. */
function sample_png(string $text): string {
    $image = imagecreatetruecolor(320, 180);
    $hash = crc32($text);
    imagefill($image, 0, 0, imagecolorallocate($image, $hash & 127, ($hash >> 8) & 127, ($hash >> 16) & 127));
    imagestring($image, 5, 16, 80, $text, imagecolorallocate($image, 255, 255, 255));
    ob_start();
    imagepng($image);
    return ob_get_clean();
}

/** Puts files (path => content) into a new draft area of the current user, as a file picker would. */
function draft_area(array $files): int {
    global $USER;
    $itemid = file_get_unused_draft_itemid();
    foreach ($files as $path => $content) {
        store_file(context_user::instance($USER->id), 'user', 'draft', $itemid, $path, $content);
    }
    return $itemid;
}

function store_file(context $context, string $component, string $area, int $itemid, string $path, string $content): void {
    global $USER;
    $folder = dirname("/{$path}");
    get_file_storage()->create_file_from_string([
        'contextid' => $context->id,
        'component' => $component,
        'filearea' => $area,
        'itemid' => $itemid,
        'filepath' => $folder === '/' ? '/' : "{$folder}/",
        'filename' => basename($path),
        'userid' => $USER->id,
    ], $content);
}

/** An editor field with embedded files; $html refers to them as @@PLUGINFILE@@/name. */
function editor_field(string $html, array $files = []): array {
    return ['text' => $html, 'format' => FORMAT_HTML, 'itemid' => draft_area($files)];
}

/** An <img> tag for a file that is stored next to the text. */
function embedded_image(string $filename): string {
    return '<img src="@@PLUGINFILE@@/' . rawurlencode($filename) . '" alt="' . s($filename) . '">';
}
