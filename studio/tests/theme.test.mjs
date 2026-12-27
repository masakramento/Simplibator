import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync, readdirSync} from 'node:fs';

const root = new URL('../web/', import.meta.url);
const read = file => readFileSync(new URL(file, root), 'utf8');

test('Studio declares the dark scheme before the first paint on every entry page', () => {
  const pages = readdirSync(root).filter(name => name.endsWith('.html'));
  assert.ok(pages.includes('sequencer.html') && pages.includes('hub-videos.html'));
  for (const name of pages) {
    const page = read(name);
    assert.equal(page.match(/name="color-scheme" content="dark"/g)?.length, 1, name);
    assert.equal(page.match(/name="theme-color" content="#0d1119"/g)?.length, 1, name);
    assert.ok(page.indexOf('name="color-scheme"') < page.indexOf('<title>'), name);
  }
  for (const file of ['projects.css', 'style.css', 'sequence.css', 'news.html']) {
    assert.match(read(file), /color-scheme:\s*dark/);
    assert.match(read(file), /#0d1119/);
  }
  assert.match(read('hub-videos.css'), /#qr\s*\{[^}]*forced-color-adjust:\s*none/);
});
