import io
import json
import unittest
import urllib.error
from unittest.mock import Mock, patch

import router

DEVICES = {
    'script.dieuhoa_giam_nhiet': {'names': 'Điều hoà - Giảm nhiệt độ', 'area': 'Bedroom', 'state': 'off'},
    'light.den_ngu': {'names': 'Đèn ngủ', 'area': 'Bedroom', 'state': 'on'},
    'sensor.temp': {'names': 'Nhiệt độ phòng', 'area': 'Bedroom', 'state': '28 °C'},
    'script.dieuhoa_26c': {'names': 'Điều hoà - 26°C', 'area': '', 'state': 'unavailable'},
}
GEMINI = ('gemini', 'g-lite', 'https://gemini', 'k1')
FREE = ('openrouter', 'free-a', 'https://openrouter', 'k2')


def tool_call(name, args, call_id='c1'):
    return {'content': None, 'tool_calls': [
        {'id': call_id, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}]}


def http_error(code, retry_after=None):
    headers = {'Retry-After': retry_after} if retry_after else {}
    return urllib.error.HTTPError('u', code, 'err', headers, io.BytesIO(b'quota'))


class RouterTests(unittest.TestCase):
    def setUp(self):
        router._cooldown.clear()
        router._cache.clear()
        patches = [
            patch.object(router, 'provider_chain', return_value=[GEMINI, FREE]),
            patch.object(router, 'home_devices', return_value=dict(DEVICES)),
            patch.object(router, 'claude_available', return_value=True),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def run_request(self, text):
        return router.answer([{'role': 'user', 'content': text}])

    # --- fast paths kept from the previous router

    def test_gold_failure_does_not_invent_prices(self):
        with patch.object(router, 'gold_answer', side_effect=TimeoutError), patch.object(router, 'chat') as chat:
            self.assertIn('PNJ', self.run_request('Giá vàng hôm nay'))
            chat.assert_not_called()

    def test_music_query_and_stop(self):
        with patch.object(router, 'music_answer', return_value='queued') as music:
            self.assertEqual(self.run_request('Phát nhạc Sơn Tùng'), 'queued')
            music.assert_called_once_with('sơn tùng')
        pending = Mock()
        with patch.object(router, '_pending_music', pending), patch.object(router, 'ha_call'):
            self.assertEqual(self.run_request('Dừng nhạc'), 'Đã dừng nhạc.')
            pending.cancel.assert_called_once()

    def test_openclaw_timestamped_youtube_song_uses_music_route(self):
        with patch.object(router, 'music_answer', return_value='queued') as music:
            self.assertEqual(self.run_request("[Sun 2026-11-08 08:26 UTC] Phát bài nhạc 'Hẹn hò' trên YouTube"), 'queued')
            music.assert_called_once_with('hẹn hò')

    def test_ac_temperature_uses_ha_directly(self):
        with patch.object(router, 'ha_call') as service, patch.object(router, 'chat') as chat:
            self.assertIn('26 độ', self.run_request('Đặt điều hoà 26 độ'))
            service.assert_called_once_with('input_number', 'set_value', {'entity_id': 'input_number.dieuhoa_temp', 'value': 26})
            chat.assert_not_called()

    def test_purifier_alarm_is_not_purifier_power(self):
        with patch.object(router, 'ha_call') as service:
            self.assertEqual(self.run_request('Bật báo động máy lọc'), 'Đã bật báo động máy lọc.')
            service.assert_called_once_with('switch', 'turn_on', {'entity_id': 'switch.zhimi_sg_874668291_rmb1_alarm_p_6_1'})

    def test_negated_command_skips_fast_path(self):
        with patch.object(router, 'ha_call') as service, patch.object(router, 'chat', return_value={'content': 'Vâng, tôi sẽ không bật.'}):
            self.assertEqual(self.run_request('Đừng bật điều hoà'), 'Vâng, tôi sẽ không bật.')
            service.assert_not_called()

    def test_device_questions_never_trigger_fast_commands(self):
        questions = ['Máy lọc không khí đang bật hay tắt, lọc còn bao nhiêu phần trăm',
                     'Điều hoà tắt chưa', 'Máy lọc bật không?', 'Quạt đang chạy mạnh hay nhẹ',
                     'Điều hoà để mấy độ']
        for question in questions:
            with patch.object(router, 'ha_call') as service, patch.object(router, 'chat', return_value={'content': 'Đang bật.'}) as chat:
                self.assertEqual(self.run_request(question), 'Đang bật.', question)
                service.assert_not_called()
                chat.assert_called_once()

    def test_plain_commands_still_use_fast_path(self):
        for command, entity in (('Bật máy lọc không khí', 'switch.zhimi_sg_874668291_rmb1_on_p_2_1'),
                                ('Tắt điều hoà giúp tôi', 'script.dieuhoa_tat')):
            with patch.object(router, 'ha_call') as service, patch.object(router, 'chat') as chat:
                self.run_request(command)
                self.assertEqual(service.call_args.args[2], {'entity_id': entity})
                chat.assert_not_called()

    def test_whisper_hallucinations_get_no_answer(self):
        for noise in (' Hãy subscribe cho kênh Ghiền Mì Gõ Để không bỏ lỡ những video hấp dẫn',
                      ' Mình chào mừng các bạn và hẹn gặp lại trong video này.',
                      'Cảm ơn các bạn đã theo dõi', ' N吾!  2...  N吾!  Tạm biệt!', '   '):
            with patch.object(router, 'chat') as chat, patch.object(router, 'ha_call') as service:
                self.assertEqual(self.run_request(noise), '', noise)
                chat.assert_not_called()
                service.assert_not_called()
        with patch.object(router, 'ha_call'):
            self.assertEqual(self.run_request('Cảm ơn, bật quạt xoay giúp mình'), 'Đã bật quạt xoay.')

    def test_stt_failure_asks_to_repeat_instead_of_silence(self):
        with patch.object(router, 'chat') as chat:
            self.assertEqual(self.run_request('[stt-error]'), router.STT_ERROR_REPLY)
            chat.assert_not_called()

    def test_logged_out_claude_is_not_used_and_llm_answers_itself(self):
        replies = [tool_call('ask_claude', {'task': 'ngày lễ sắp tới'}), {'content': 'Dạ, sắp tới là Giáng sinh 25/12 ạ.'}]
        with patch.object(router, 'claude_available', return_value=False),                 patch.object(router, 'chat', side_effect=replies) as chat, patch.object(router, 'runner') as runner:
            self.assertEqual(self.run_request('Sắp tới có ngày lễ gì'), 'Dạ, sắp tới là Giáng sinh 25/12 ạ.')
        runner.assert_not_called()
        self.assertIn('không dùng được', chat.call_args_list[1].args[1][-1]['content'])
        with patch.object(router, 'claude_available', return_value=False), patch.object(router, 'runner') as runner:
            self.assertEqual(self.run_request('Jarvis ơi, tra giá xăng'), router.CLAUDE_LOGGED_OUT_REPLY)

    def test_upcoming_holidays_skip_past_days(self):
        text = router.upcoming_holidays(router.datetime(2026, 11, 21).date())
        self.assertTrue(text.startswith('Đêm Giáng sinh 24/12/2026 (còn 33 ngày)'))
        self.assertNotIn('Nhà giáo', text)
        self.assertIn('Tết Nguyên Đán (mùng 1) 6/2/2027', text)

    def test_claude_reply_says_the_result_will_be_read_aloud(self):
        replies = [tool_call('ask_claude', {'task': 'tra giá xăng'}), {'content': 'Dạ, anh chờ một chút nhé.'}]
        with patch.object(router, 'chat', side_effect=replies), patch.object(router, 'runner', return_value={'status': 'started'}):
            self.assertIn('đọc kết quả', self.run_request('Giá xăng hôm nay'))

    def test_wake_word_echo_is_not_a_music_request(self):
        for echo in ('Nghe ông Travis.', 'em nghe Jarvis', 'Dạ, nghe gia vít'):
            with patch.object(router, 'music_answer') as music, patch.object(router, 'chat') as chat:
                self.assertEqual(self.run_request(echo), '', echo)
                music.assert_not_called()
                chat.assert_not_called()
        with patch.object(router, 'music_answer', return_value='queued') as music:
            self.assertEqual(self.run_request('Cho em nghe bài Hẹn hò'), 'queued')

    def test_speakers_own_wake_reply_is_stripped(self):
        with patch.object(router, 'chat') as chat:
            self.assertEqual(self.run_request('Dạ, em nghe.'), '')
            chat.assert_not_called()
        with patch.object(router, 'ha_call') as service:
            self.assertEqual(self.run_request('Dạ em nghe. Bật máy lọc không khí'), 'Đã bật máy lọc không khí.')
            service.assert_called_once()

    def test_wake_word_spoken_into_open_mic_is_stripped(self):
        for spoken in (' Hi Chá Vê!', 'Hey Jarvis', 'hây gia vít.'):
            with patch.object(router, 'chat') as chat:
                self.assertEqual(self.run_request(spoken), router.WAKE_ONLY_REPLY, spoken)
                chat.assert_not_called()
        with patch.object(router, 'ha_call') as service:
            self.assertEqual(self.run_request('Hey Jarvis, tắt điều hoà'), 'Đã tắt điều hoà.')
            service.assert_called_once()
        with patch.object(router, 'chat', return_value={'content': 'Jarvis là trợ lý.'}) as chat:
            self.assertEqual(self.run_request('Jarvis là ai'), 'Jarvis là trợ lý.')
            self.assertEqual(chat.call_args.args[1][-1]['content'], 'Jarvis là ai')

    def test_music_requests_phrased_differently_skip_the_llm(self):
        for spoken, query in (('Tìm bài Hẹn hò trên YouTube để phát', 'hẹn hò'),
                              ('tìm và phát bài Hẹn hò', 'hẹn hò'),
                              ('Phát bài nhạc hẹn hò trên youtube', 'hẹn hò'),
                              ('cho em nghe Chúng ta của hiện tại', 'chúng ta của hiện tại')):
            with patch.object(router, 'music_answer', return_value='queued') as music, patch.object(router, 'chat') as chat:
                self.assertEqual(self.run_request(spoken), 'queued', spoken)
                music.assert_called_once_with(query)
                chat.assert_not_called()

    def test_llm_music_answer_always_says_tim_bai_for_the_firmware(self):
        replies = [tool_call('play_music', {'query': 'mùa thu cho em'}), {'content': 'Dạ, nhạc sẽ phát ngay ạ.'}]
        with patch.object(router, 'chat', side_effect=replies), patch.object(router, 'music_answer'):
            reply = self.run_request('Mở cho mình một bài nhạc buồn mùa thu')
        self.assertIn('tìm bài', reply.lower())
        # Fast path: the real music_answer text (background search thread not started).
        with patch.object(router.threading, 'Thread'):
            self.assertIn('tìm bài', self.run_request('Phát bài Hẹn hò').lower())

    def test_vague_music_request_goes_to_llm(self):
        with patch.object(router, 'music_answer') as music, patch.object(router, 'chat', return_value={'content': 'Bạn thích nhạc gì?'}):
            self.run_request('Phát bài nhạc gì nghe coi?')
            music.assert_not_called()

    def test_music_tool_does_not_claim_playing_and_failure_is_spoken(self):
        with patch.object(router, 'music_answer') as music:
            result = router.run_tool('play_music', {'query': 'hẹn hò'}, DEVICES, [])
            music.assert_called_once_with('hẹn hò')
            self.assertEqual(result['status'], 'searching')
        with patch.object(router, 'search_music', side_effect=router.urllib.error.URLError('down')), \
                patch.object(router, 'ha_call') as service, patch.object(router, 'play_later') as play:
            router.search_and_play_music('hẹn hò', 0, router.time.time())
            play.assert_not_called()
            self.assertEqual(service.call_args.args[:2], ('tts', 'speak'))
            self.assertIn('không tìm được bài hẹn hò', service.call_args.args[2]['message'])

    def test_stream_url_carries_two_fallback_sources(self):
        self.assertEqual(router.stream_url(['aaaaaa1', 'bbbbbb2', 'cccccc3', 'dddddd4']),
                         router.MUSIC_STREAM_BASE + '/stream/aaaaaa1?alt=bbbbbb2,cccccc3')
        self.assertEqual(router.stream_url(['aaaaaa1']), router.MUSIC_STREAM_BASE + '/stream/aaaaaa1')

    def watch(self, states):
        generation = router._music_generation
        with patch.object(router, 'MUSIC_WATCH_INTERVAL', 0), patch.object(router, 'ha_call') as service, \
                patch.object(router, 'http_json', side_effect=states), patch.object(router, 'ha_headers', return_value={}):
            router.watch_music('hẹn hò', generation)
        return [call.args[:2] for call in service.call_args_list]

    def test_watch_music_accepts_real_playback(self):
        ours = {'media_content_id': 'http://127.0.0.1:8788/stream/aaaaaa1'}
        calls = self.watch([{'state': 'playing', 'attributes': {**ours, 'media_position': 0}},
                            {'state': 'playing', 'attributes': {**ours, 'media_position': 3}}])
        self.assertNotIn(('tts', 'speak'), calls)

    def test_watch_music_reports_when_all_sources_failed(self):
        ours = {'media_content_id': 'http://127.0.0.1:8788/stream/aaaaaa1'}
        calls = self.watch([{'state': 'playing', 'attributes': {**ours, 'media_position': 0}},
                            {'state': 'off', 'attributes': ours}])
        self.assertIn(('tts', 'speak'), calls)

    def test_watch_music_ignores_the_spoken_reply_and_stops_when_superseded(self):
        tts = {'media_content_id': 'http://192.168.2.18:8123/api/tts_proxy/x.mp3', 'media_position': 2}
        ours = {'media_content_id': 'http://127.0.0.1:8788/stream/aaaaaa1', 'media_position': 5}
        calls = self.watch([{'state': 'playing', 'attributes': tts}, {'state': 'playing', 'attributes': ours}])
        self.assertNotIn(('tts', 'speak'), calls)
        generation = router._music_generation
        router._music_generation += 1
        with patch.object(router, 'MUSIC_WATCH_INTERVAL', 0), patch.object(router, 'ha_call') as service:
            router.watch_music('hẹn hò', generation)
        service.assert_not_called()

    VCB_XML = """<ExrateList><DateTime>11/14/2026 7:54:49 PM</DateTime>
<Exrate CurrencyCode="USD" CurrencyName="US DOLLAR" Buy="26,120.00" Transfer="26,150.00" Sell="26,390.00" />
<Exrate CurrencyCode="EUR" CurrencyName="EURO" Buy="27,707.83" Transfer="27,987.71" Sell="29,169.60" /></ExrateList>"""

    def test_exchange_rate_fast_path_for_dollar_questions(self):
        for spoken in ('Tìm tỉ giá $ với tiền việc', 'Giá đồ la hôm nay bao nhiêu?', 'Giá tiền đô lá', 'tỷ giá usd'):
            with patch.object(router, 'http_text', return_value=self.VCB_XML), patch.object(router, 'chat') as chat:
                router._cache.clear()
                reply = self.run_request(spoken)
                chat.assert_not_called()
                self.assertIn('đô la Mỹ mua vào 26.120 đồng, bán ra 26.390 đồng', reply, spoken)
                self.assertIn('19:54 ngày 14/11', reply)

    def test_other_currencies_go_through_the_tool(self):
        with patch.object(router, 'http_text', return_value=self.VCB_XML):
            self.assertIn('euro', router.run_tool('exchange_rate', {'currency': 'eur'}, DEVICES, [])['message'])
        with patch.object(router, 'chat', return_value={'content': 'Dạ, euro bán ra 29.170 đồng.'}) as chat:
            self.run_request('Tỉ giá euro bao nhiêu')
            chat.assert_called_once()

    def test_llm_can_hand_web_lookups_to_claude(self):
        replies = [tool_call('ask_claude', {'task': 'tra giá xăng hôm nay'}), {'content': 'Dạ, em đang nhờ Claude tra ạ.'}]
        with patch.object(router, 'chat', side_effect=replies), \
                patch.object(router, 'runner', return_value={'status': 'started'}) as runner:
            router.answer([{'role': 'user', 'content': 'Giá xăng hôm nay bao nhiêu'}], 'telegram', 42)
        runner.assert_called_once_with('/task', {'text': 'tra giá xăng hôm nay', 'new': False, 'telegram_chat_id': 42})

    # --- Telegram

    def test_telegram_claude_command_reports_back_to_chat(self):
        for text in ('/claude kiểm tra ổ đĩa', 'Claude ơi kiểm tra ổ đĩa'):
            with patch.object(router, 'runner', return_value={'status': 'started'}) as runner:
                reply = router.answer([{'role': 'user', 'content': text}], 'telegram', 42)
                runner.assert_called_once_with('/task', {'text': 'kiểm tra ổ đĩa', 'new': False, 'telegram_chat_id': 42})
                self.assertIn('nhắn kết quả ở đây', reply)

    def test_slash_claude_is_not_a_voice_trigger(self):
        with patch.object(router, 'runner') as runner, patch.object(router, 'chat', return_value={'content': 'ok'}):
            router.answer([{'role': 'user', 'content': '/claude kiểm tra'}])
            runner.assert_not_called()

    def test_telegram_text_skips_stt_noise_filter_and_gets_longer_prompt(self):
        with patch.object(router, 'chat', return_value={'content': 'Bạn vào YouTube để đăng ký.'}) as chat:
            reply = router.answer([{'role': 'user', 'content': 'Cách subscribe kênh YouTube?'}], 'telegram', 42)
            self.assertEqual(reply, 'Bạn vào YouTube để đăng ký.')
            self.assertTrue(chat.call_args.args[1][0]['content'].startswith(router.TELEGRAM_NOTE))

    # --- "Claude ơi" hand-off

    def test_claude_trigger_variants_go_to_runner_not_devices(self):
        for spoken in ('Claude ơi, tắt điều hoà lúc 11 giờ', 'claude ơi tắt điều hoà lúc 11 giờ',
                       'Cờ-lốt ơi tắt điều hoà lúc 11 giờ', 'Clô ơi: tắt điều hoà lúc 11 giờ', 'Claude Code ơi tắt điều hoà lúc 11 giờ',
                       'Cloth ơi tắt điều hoà lúc 11 giờ', 'Cloud ơi, tắt điều hoà lúc 11 giờ'):
            with patch.object(router, 'runner', return_value={'status': 'started'}) as runner, \
                    patch.object(router, 'ha_call') as service, patch.object(router, 'chat') as chat:
                self.assertIn('đang nhờ Claude', self.run_request(spoken), spoken)
                runner.assert_called_once_with('/task', {'text': 'tắt điều hoà lúc 11 giờ', 'new': False})
                service.assert_not_called()
                chat.assert_not_called()

    def test_jarvis_oi_goes_to_claude_code(self):
        for spoken in ('Jarvis ơi, tra giá xăng hôm nay', 'Gia vít ơi tra giá xăng hôm nay', 'Javis ơi: tra giá xăng hôm nay',
                       'Chá vê ơi tra giá xăng hôm nay'):
            with patch.object(router, 'runner', return_value={'status': 'started'}) as runner, patch.object(router, 'chat') as chat:
                self.assertIn('đang nhờ Claude', self.run_request(spoken), spoken)
                runner.assert_called_once_with('/task', {'text': 'tra giá xăng hôm nay', 'new': False})
                chat.assert_not_called()
        with patch.object(router, 'runner') as runner:
            self.assertEqual(self.run_request('Hey Jarvis'), router.WAKE_ONLY_REPLY)
            runner.assert_not_called()

    def test_claude_word_inside_sentence_is_not_a_trigger(self):
        with patch.object(router, 'runner') as runner, patch.object(router, 'chat', return_value={'content': 'Claude là AI.'}):
            self.assertEqual(self.run_request('Claude là gì vậy'), 'Claude là AI.')
            runner.assert_not_called()

    def test_bare_trigger_asks_then_next_turn_is_the_task(self):
        with patch.object(router, 'runner', return_value={'status': 'started'}) as runner:
            self.assertEqual(self.run_request('Claude ơi'), router.CLAUDE_ASK)
            runner.assert_not_called()
            router.answer([{'role': 'user', 'content': 'Claude ơi'}, {'role': 'assistant', 'content': router.CLAUDE_ASK},
                           {'role': 'user', 'content': 'Cài giúp mình htop'}])
            runner.assert_called_once_with('/task', {'text': 'Cài giúp mình htop', 'new': False})

    def test_claude_status_cancel_new_and_busy(self):
        with patch.object(router, 'runner', return_value={'running': {'task': 'cài htop', 'seconds': 130}}):
            self.assertIn('vẫn đang làm', self.run_request('Claude ơi, xong chưa'))
        with patch.object(router, 'runner', return_value={'last': {'ok': True, 'summary': 'Đã cài htop.'}}):
            self.assertIn('Đã cài htop.', self.run_request('Claude ơi xong chưa'))
        with patch.object(router, 'runner', return_value={'status': 'cancelled'}) as runner:
            self.assertIn('Đã huỷ', self.run_request('Claude ơi, dừng lại'))
            runner.assert_called_once_with('/cancel', {})
        with patch.object(router, 'runner', return_value={'status': 'started'}) as runner:
            self.run_request('Claude ơi, việc mới: kiểm tra ổ đĩa')
            runner.assert_called_once_with('/task', {'text': 'kiểm tra ổ đĩa', 'new': True})
        with patch.object(router, 'runner', return_value={'status': 'busy', 'task': 'cài htop'}):
            self.assertIn('đang bận', self.run_request('Claude ơi kiểm tra RAM'))

    def test_runner_down_is_reported(self):
        with patch.object(router, 'runner', side_effect=ConnectionRefusedError):
            self.assertIn('chưa kết nối được Claude Code', self.run_request('Claude ơi kiểm tra RAM'))

    # --- LLM with tools

    def test_paraphrased_command_is_executed_through_tool(self):
        replies = [tool_call('call_service', {'domain': 'script', 'service': 'turn_on', 'entity_id': 'script.dieuhoa_giam_nhiet'}),
                   {'content': 'Đã **giảm** nhiệt độ điều hoà.'}]
        with patch.object(router, 'chat', side_effect=replies) as chat, patch.object(router, 'ha_call') as service:
            self.assertEqual(self.run_request('Trong phòng hơi bức, cho mát hơn chút'), 'Đã giảm nhiệt độ điều hoà.')
            service.assert_called_once_with('script', 'turn_on', {'entity_id': 'script.dieuhoa_giam_nhiet'})
            second_messages = chat.call_args_list[1].args[1]
            self.assertEqual(second_messages[-2]['tool_calls'][0]['id'], 'c1')
            self.assertEqual(json.loads(second_messages[-1]['content']), {'ok': True})
            self.assertIn('script.dieuhoa_giam_nhiet', second_messages[0]['content'])

    def test_missing_service_defaults_to_turn_on_for_scripts(self):
        devices = {**DEVICES, 'script.dieuhoa_bat': {'names': 'Điều hoà - Bật', 'area': '', 'state': 'off'}}
        with patch.object(router, 'ha_call') as service:
            result = router.tool_call_service({'domain': 'script', 'entity_id': 'script.dieuhoa_bat', 'data': {}}, devices, [])
        self.assertTrue(result['ok'])
        service.assert_called_once_with('script', 'turn_on', {'entity_id': 'script.dieuhoa_bat'})
        with patch.object(router, 'ha_call') as service:
            result = router.tool_call_service({'domain': 'light', 'entity_id': 'light.den_ngu'}, DEVICES, [])
        self.assertIn('Thiếu service', result['error'])
        service.assert_not_called()

    def test_hub_climate_entity_is_hidden_from_the_llm(self):
        self.assertTrue(router.HA_EXCLUDE_RE.search('climate.esphome_hub_ir_dieu_hoa_samsung'))

    def test_unknown_or_readonly_entities_are_refused(self):
        actions = []
        for args in ({'domain': 'lock', 'service': 'unlock', 'entity_id': 'lock.front'},
                     {'domain': 'light', 'service': 'turn_on', 'entity_id': 'light.unknown'},
                     {'domain': 'sensor', 'service': 'turn_on', 'entity_id': 'sensor.temp'},
                     {'domain': 'switch', 'service': 'turn_on', 'entity_id': 'light.den_ngu'},
                     {'domain': 'script', 'service': 'turn_on', 'entity_id': 'script.dieuhoa_26c'}):
            with patch.object(router, 'ha_call') as service:
                self.assertFalse(router.tool_call_service(args, DEVICES, actions)['ok'])
                service.assert_not_called()
        self.assertEqual(actions, [])

    def test_quota_error_falls_back_and_cools_down(self):
        calls = []

        def fake_chat(provider, messages, timeout):
            calls.append(provider[1])
            if provider is GEMINI:
                raise router.ProviderError('HTTP 429', 900)
            return {'content': 'Xin chào'}

        with patch.object(router, 'chat', side_effect=fake_chat):
            self.assertEqual(self.run_request('Xin chào'), 'Xin chào')
            self.assertEqual(self.run_request('Xin chào lần nữa'), 'Xin chào')
        self.assertEqual(calls, ['g-lite', 'free-a', 'free-a'])

    def test_slow_model_is_hedged_and_the_winner_handles_later_rounds(self):
        calls = []

        def fake_chat(provider, messages, timeout):
            calls.append(provider[1])
            if provider is GEMINI and len(calls) == 1:
                router.time.sleep(0.5)  # Gemini's occasional slow answer
                return {'content': 'chậm'}
            if len(messages) == 2:  # first round: ask for a tool
                return tool_call('call_service', {'domain': 'light', 'service': 'turn_on', 'entity_id': 'light.den_ngu'})
            return {'content': 'Dạ, đã bật đèn ngủ.'}

        with patch.object(router, 'HEDGE_AFTER', 0.05), patch.object(router, 'chat', side_effect=fake_chat), \
                patch.object(router, 'ha_call') as service:
            self.assertEqual(self.run_request('Mở đèn ngủ lên'), 'Dạ, đã bật đèn ngủ.')
        service.assert_called_once()
        self.assertEqual(calls, ['g-lite', 'free-a', 'free-a'])

    def test_hedge_prefers_a_different_provider(self):
        second_gemini = ('gemini', 'g-31', 'https://gemini', 'k1')
        calls = []

        def fake_chat(provider, messages, timeout):
            calls.append(provider[1])
            if provider[0] == 'gemini':
                router.time.sleep(0.5)
            return {'content': 'Dạ.'}

        with patch.object(router, 'provider_chain', return_value=[GEMINI, second_gemini, FREE]), \
                patch.object(router, 'HEDGE_AFTER', 0.05), patch.object(router, 'chat', side_effect=fake_chat):
            self.assertEqual(self.run_request('Kể chuyện cười đi'), 'Dạ.')
        self.assertEqual(calls[:2], ['g-lite', 'free-a'])

    def test_retry_after_header_sets_cooldown(self):
        with patch.object(router, 'http_json', side_effect=http_error(429, '120')):
            with self.assertRaises(router.ProviderError) as raised:
                router.chat(GEMINI, [], 5)
        self.assertEqual(raised.exception.cooldown, 120)

    def test_failure_after_action_is_not_retried_on_next_model(self):
        replies = [tool_call('call_service', {'domain': 'light', 'service': 'toggle', 'entity_id': 'light.den_ngu'}),
                   router.ProviderError('HTTP 503', 60)]
        with patch.object(router, 'chat', side_effect=replies) as chat, patch.object(router, 'ha_call') as service:
            self.assertEqual(self.run_request('Đảo trạng thái đèn ngủ'), 'Đã thực hiện xong.')
            self.assertEqual(service.call_count, 1)
            self.assertEqual(chat.call_count, 2)

    def test_all_providers_failing_gives_apology(self):
        with patch.object(router, 'chat', side_effect=router.ProviderError('down', 60)):
            self.assertIn('thử lại sau', self.run_request('Giải thích vì sao trời xanh'))

    def test_lottery_tool_reaches_model(self):
        replies = [tool_call('lottery_results', {'region': 'bac'}), {'content': 'Giải đặc biệt 75451.'}]
        with patch.object(router, 'chat', side_effect=replies) as chat, \
                patch.object(router, 'lottery_results', return_value={'ok': True, 'results': ['ĐB: 75451']}) as lottery:
            self.assertEqual(self.run_request('Xổ số miền Bắc hôm qua về gì'), 'Giải đặc biệt 75451.')
            lottery.assert_called_once_with('bac', 1)
            self.assertIn('75451', chat.call_args_list[1].args[1][-1]['content'])

    def test_lottery_feed_parsing_splits_glued_prizes(self):
        xml = """<rss><channel><item><title>KẾT QUẢ XỔ SỐ MIỀN NAM NGÀY 13/11</title>
<description>[Bình Dương]
ĐB: 033617
7: 4308: 41</description></item><item><title>NGÀY 12/11</title><description>x</description></item></channel></rss>"""
        results = router.parse_lottery(xml, 1)
        self.assertEqual(len(results), 1)
        self.assertIn('7: 430\n8: 41', results[0])


if __name__ == '__main__':
    unittest.main()
