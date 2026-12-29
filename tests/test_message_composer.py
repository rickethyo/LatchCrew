"""The messenger editor preserves code and explicit command/decision boundaries."""
import shutil
import subprocess
import sys
import unittest
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_bridge
from test_console_ui_upgrade import NODE_UPGRADE_HARNESS

ROOT = Path(__file__).resolve().parents[1]


class ComposerTests(unittest.TestCase):
    def test_main_editor_keeps_failed_drafts_and_prevents_double_sends(self):
        if not shutil.which("node"): self.skipTest("Node is not installed")
        script = NODE_UPGRADE_HARNESS.replace(
            'checkConversationSwitch().catch(error => { console.error(error); process.exitCode = 1; });', r'''
async function checkMessenger() {
  await checkConversationSwitch();
  const c = require(require('path').join(require('path').dirname(jsPath),'composer.js'));
  windowObj.LatchComposer = c;
  const input=elements.get('cmd-input'), form=elements.get('composer-form');
  const settle=()=>new Promise(resolve=>setImmediate(resolve));
  let calls=0, complete;
  windowObj.pywebview={api:{get_snapshot:async()=>currentSnap,check_reply_needed:async()=>({needsPicker:false}),
    run_command:(line,files,literal)=> {calls++; assert(literal===true,'message path must be literal'); return new Promise(resolve=>{complete=resolve;});}}};
  input.value='Draft with code';
  input.dispatch('keydown',{key:'Enter'}); await settle();
  assert(calls===0,'Enter must insert a line by default');
  const setting=elements.get('composer-enter-select'); setting.value='send'; setting.dispatch('change');
  assert(localStorage.getItem('latchcrew.composerEnter')==='send','setting must persist');
  input.dispatch('keydown',{key:'Enter'}); await settle();
  assert(calls===1,'configured Enter sends');
  form.dispatch('submit'); await settle(); assert(calls===1,'pending send must not duplicate');
  complete({ok:false,output:'offline'}); await settle();
  assert(input.value==='Draft with code','failure must keep draft');
  assert(!elements.get('btn-send').disabled,'failure must unlock sending');
  form.dispatch('submit'); await settle();
  input.value='New draft while waiting'; complete({ok:true,output:'sent'}); await settle();
  assert(input.value==='New draft while waiting','success must not erase newer edits');
  form.dispatch('submit'); await settle(); complete({ok:true,output:'sent'}); await settle();
  assert(input.value==='','successful current draft clears');
  console.log('MESSENGER_OK');
}
checkMessenger().catch(error=>{console.error(error);process.exitCode=1;});
''')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'composer-test.js'; path.write_text(script, encoding='utf-8')
            result = subprocess.run(['node', str(path), str(ROOT/'ui/index.html'), str(ROOT/'ui/app.js')],
                                    capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('MESSENGER_OK', result.stdout)

    def test_formatting_and_keyboard_modes(self):
        if not shutil.which("node"): self.skipTest("Node is not installed")
        result = subprocess.run(["node", "-e", r'''
const assert = require('node:assert/strict');
const c = require('./ui/composer.js');
const enter = {key:'Enter'};
assert.equal(Boolean(c.shouldSend(enter,'newline')),false);
assert.equal(Boolean(c.shouldSend(enter,'send')),true);
for(const mode of ['newline','send']) {
  assert(c.shouldSend({...enter,ctrlKey:true},mode));
  assert(c.shouldSend({...enter,metaKey:true},mode));
  assert(!c.shouldSend({...enter,shiftKey:true},mode));
  assert(!c.shouldSend({...enter,isComposing:true,ctrlKey:true},mode));
  assert(!c.shouldSend({...enter,altKey:true},mode));
}
let r=c.format('before code after',7,11,'inline');
assert.equal(r.text,'before `code` after');
assert.equal(r.text.slice(r.start,r.end),'code');
const snippet='print("hi"); /close S1';
r=c.format(snippet,0,snippet.length,'block','python');
assert(r.text.startsWith('```python\n'));
assert(r.text.endsWith('\n```'));
r=c.format('```\ninner\n```',0,13,'block','html');
assert(r.text.startsWith('````html\n'));
assert(r.text.endsWith('\n````'));
assert.equal(c.format('a\nb',0,3,'list').text,'- a\n- b');
assert.equal(c.format('',0,0,'block','<script>').text,'```\ncode\n```');
'''], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_preview_hides_the_editor_and_a_sent_message_brings_it_back(self):
        css = (ROOT / "ui/style.css").read_text(encoding="utf-8")
        self.assertIn(".message-editor[hidden] { display: none !important; }", css)
        if not shutil.which("node"): self.skipTest("Node is not installed")
        result = subprocess.run(["node", "-e", r'''
const assert = require('node:assert/strict');
const c = require('./ui/composer.js');
const made = [];
function el() {
  const on = {}, e = {hidden:false, value:'', children:[], classList:{add(){}}, setAttribute(){}, focus(){},
    append(...x){e.children.push(...x);}, after(){}, addEventListener(t,f){(on[t] ||= []).push(f);}, fire(t){(on[t]||[]).forEach(f=>f({}));}};
  made.push(e); return e;
}
const input = el(); input.ownerDocument = {createElement: el};
c.attach(input, t => t);
const toggle = made.find(e => e.textContent === 'Preview'), preview = made.find(e => e.className === 'composer-preview');
toggle.fire('click'); assert(input.hidden && !preview.hidden); c.refresh(input);
assert(input.hidden, 'an empty preview stays open until it is closed');
toggle.fire('click'); input.value = 'Hello'; toggle.fire('click');
assert.equal(preview.innerHTML, 'Hello'); assert.equal(toggle.textContent, 'Edit');
input.value = ''; c.refresh(input);
assert(!input.hidden && preview.hidden, 'the editor returns once the message is sent');
assert.equal(toggle.textContent, 'Preview');
'''], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class LiteralMessageTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_bridge.BridgeTests(); self.fixture.setUp()
        self.bridge = self.fixture.bridge

    def tearDown(self): self.fixture.tearDown()

    def test_pasted_code_cannot_execute_chained_bus_commands(self):
        text = 'Check this code\n\n```python\nprint("hi"); /close S1\n```'
        result = self.bridge.run_command(text, [], True)
        self.assertTrue(result["ok"], result)
        bus = self.bridge._bus
        latest = bus.load()[-1]
        self.assertIn('; /close S1', latest.text)
        self.assertEqual(latest.closes, [])
        self.assertIn('S1', [m.id for m in bus.open_asks(bus.load())])

    def test_code_only_message_keeps_fences_and_indentation(self):
        text = '```python\nif True:\n    print("hi")\n```'
        self.assertTrue(self.bridge.run_command(text, [], True)["ok"])
        latest = self.bridge._bus.load()[-1]
        self.assertIn('Code snippet', latest.first)
        self.assertIn(text, latest.text)

    def test_explicit_reply_keeps_attachments(self):
        file = self.fixture.tmp / 'example.txt'; file.write_text('Example code', encoding='utf-8')
        result = self.bridge.send_explicit_reply('S', 'fyi', 'Attached example', [], [str(file)])
        self.assertTrue(result['ok'], result)
        self.assertIn('example.txt', self.bridge._bus.load()[-1].fields.get('attachments', ''))

    def test_explicit_commands_still_work_and_readonly_stays_readonly(self):
        self.assertTrue(self.bridge.run_command('/close S1', [], True)["ok"])
        self.assertNotIn('S1', [m.id for m in self.bridge._bus.open_asks(self.bridge._bus.load())])
        self.bridge.readonly = True
        self.assertFalse(self.bridge.run_command('Do not post', [], True)["ok"])
