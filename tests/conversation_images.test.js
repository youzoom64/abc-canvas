const {test} = require('node:test');
const assert = require('node:assert/strict');
const images = require('../static/js/conversation_images.js');

test('Windows image paths preserve Japanese, spaces and escaped separators', () => {
  const parts = images.segments('```text\nJ:\\workspaces\\ABC 公開テスト space\\\\generated_images\\picture.png\n```');
  assert.equal(parts[0].path, 'J:/workspaces/ABC 公開テスト space/generated_images/picture.png');
  assert.equal(parts.length, 1);
});
test('Markdown image links and multiple paths become individual thumbnails', () => {
  const paths = images.segments('![絵](<J:/画像 1/a.png>)\nJ:/画像 2/b.JPG').filter(x => x.path);
  assert.deepEqual(paths.map(x => x.path), ['J:/画像 1/a.png', 'J:/画像 2/b.JPG']);
  assert.equal(images.imageUrl(paths[0].path), '/api/local-path/image?path=J%3A%2F%E7%94%BB%E5%83%8F%201%2Fa.png');
  assert.deepEqual(images.segments('![絵](<J:/画像 1/a.png>)'), [{path:'J:/画像 1/a.png'}]);
});
test('Non-image files, scripts and remote URLs stay text', () => {
  for (const input of ['J:/a.png.exe', 'J:/foo.txt', 'https://example.com/a.png', '<script>alert(1)</script>']) {
    assert.deepEqual(images.segments(input), [{text: input}]);
  }
});
