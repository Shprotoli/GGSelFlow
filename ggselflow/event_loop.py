from asyncio import CancelledError, create_task, Queue, sleep, Task, gather
from typing import Callable

from ggselflow.enums import Operation
from ggselflow.settings import RESULT_QUEUE_SIZE, validate_delay
from ggselflow.api.calls import to_project_exception
from ggselflow.handlers.handler import Handler
from ggselflow.logger.loggers import GLogger

logger = GLogger(__name__)


class EventLoop:
    def __init__(
            self,
            delay: float,
            events_subscribed: dict[str, Handler],
    ):
        """
        Инициализирует цикл обработки событий.

        :class:`EventLoop` является центральным механизмом запуска обработчиков
        событий. Он отвечает за регулярную проверку зарегистрированных событий
        и асинхронный запуск соответствующих обработчиков,
        унаследованных от :class:`Handler`.

        Цикл работает в фоновом режиме и периодически проверяет наличие задач,
        связанных с подписанными событиями. Обрабатываются только события,
        на которые были зарегистрированы обработчики, что позволяет избежать
        выполнения лишней логики для неиспользуемых событий.

        :param delay:
            Интервал ожидания между итерациями цикла событий в секундах.
            Определяет, как часто :class:`EventLoop` будет проверять очередь
            задач и состояние зарегистрированных событий.

        :param events_subscribed:
            Словарь зарегистрированных обработчиков событий.
            Ключом является идентификатор события, а значением —
            объект обработчика, реализующий логику обработки данного события.

            Пример::

                {
                    "chats": ChatHandler(),
                }

            Обработчики добавляются через механизм подписки,
            например, с использованием декоратора ``@bot.subscribe``.


        :ivar _delay:
            Задержка между итерациями цикла событий.

        :ivar _task_queue:
            Зарегистрированные обработчики событий,
            доступные для выполнения.

        :ivar _result_task_queue:
            Очередь результатов выполнения задач.
            Используется для передачи результатов работы обработчиков
            в последующие этапы обработки.
        """
        validate_delay(delay)
        self._delay = delay
        self._result_task_queue = Queue(maxsize=RESULT_QUEUE_SIZE)
        self._task_queue = events_subscribed
        # Сильные ссылки на задачи передачи результата в очередь: event loop хранит только слабые,
        # и ожидающая места в очереди задача могла быть собрана сборщиком мусора вместе с результатом
        self._background_tasks: set[Task] = set()

    async def listen(self):
        worker_task = create_task(self.worker())
        producer_task = create_task(self.producer())

        try:
            await gather(
                worker_task,
                producer_task,
            )
        finally:
            for task in (worker_task, producer_task):
                if not task.done():
                    task.cancel()
            await gather(worker_task, producer_task, return_exceptions=True)

    async def worker(self):
        """
        Обрабатывает результаты задач, подготовленных методом :py:meth:`Handler._update`.

        Метод получает завершенные задачи из очереди результатов и передает
        полученные данные соответствующему обработчику через функцию,
        сохраненную вместе с задачей.

        Вызов обработчика выполняется через `dispatch_func` (которая является :py:meth:`Handler.dispatch`),
        куда передается результат выполнения задачи (который лежит в `task.result()`)
        и глобальная очередь задач `task_queue_` (она же :py:meth:`EventLoop._task_queue`)


        Например, для :py:class:`ChatHandler` результатом задачи (который лежит в `task.result()`) может быть ответ
        API GGSel с информацией о чатах с непрочитанными сообщениями. Этот результат
        передается в обработчик, который выполняет дальнейшую обработку событий.
        """
        while True:
            task, dispatch_func, task_queue_ = await self._result_task_queue.get()

            try:
                result = task.result()
            except CancelledError:
                logger.warning("Запрос обработчика был отменён.")
                self._restore_handler(dispatch_func, task_queue_)
            except Exception as error:
                project_error = to_project_exception(error, operation=Operation.EVENT_UPDATE)
                logger.exception(
                    f"Не удалось получить событие [{project_error.code}].",
                    project_error,
                )
                self._restore_handler(dispatch_func, task_queue_)
            else:
                try:
                    dispatch_func(result, task_queue_)
                except Exception as error:
                    project_error = to_project_exception(error, operation=Operation.EVENT_DISPATCH)
                    logger.exception(
                        f"Не удалось запустить обработку события [{project_error.code}].",
                        project_error,
                    )
                    self._restore_handler(dispatch_func, task_queue_)
            finally:
                self._result_task_queue.task_done()

    async def producer(self):
        """
        Запускает цикл обновления зарегистрированных обработчиков событий.

        Метод является производителем задач (:term:`producer`) в архитектуре :class:`EventLoop`.
        Он выполняется в бесконечном цикле и периодически проверяет список зарегистрированных обработчиков.

        Для каждого найденного обработчика метод выполняет регистрацию обновления:
        удаляет обработчик из текущей очереди задач и вызывает его метод
        :py:meth:`Handler.update`, передавая callback-функцию :py:meth:`EventLoop._done_callback`

        После завершения работы обработчика результат выполнения задачи будет автоматически передан
        в очередь результатов :py:attr:`EventLoop._result_task_queue` через callback-механизмы.

        Такой подход позволяет разделить процесс получения событий и их обработку:
        - :py:meth:`producer` отвечает за запуск и обновление обработчиков;
        - :py:class:`Handler` отвечает за получение данных;
        - :py:meth:`worker` отвечает за обработку результатов выполнения.

        Цикл выполняется с задержкой, указанной при создании объекта :py:class:`EventLoop`.


        :ivar _task_queue:
            Словарь зарегистрированных обработчиков событий.
            Каждый обработчик извлекается из очереди и запускается только один раз за цикл

        :ivar _done_callback:
            Callback-функция, используемая обработчиками для передачи результатов
            выполнения обратно в :class:`EventLoop`.
        """
        while True:
            for handler_title, handler in list(self._task_queue.items()):
                handler: Handler

                if handler.is_running:
                    # Подписка добавлена во время итерации: обработчик вернётся в реестр после неё
                    continue

                logger.debug(
                    f"Обработка события `{handler_title}` <class: {handler.__class__.__name__} | call func: update>")

                self._task_queue.pop(handler_title)
                handler.update(self._done_callback)

            await sleep(self._delay)

    def _done_callback(
            self,
            task: Task,
            dispatch_func: Callable,
    ):
        """
        Функция callback-адаптер, для вызова асинхронной функции :py:meth:`EventLoop._put_result`,
        котора сохранит результат работы

        :param task: Task, созданный в :py:meth:`Handler.update`
        :param dispatch_func: Функция :py:meth:`Handler.dispatch` у класса, наследующегося от :py:class:`Handler`
        """
        put_task = create_task(self._put_result(task, dispatch_func))
        self._background_tasks.add(put_task)
        put_task.add_done_callback(self._background_tasks.discard)
        put_task.add_done_callback(self._log_background_task_error)

    async def _put_result(
            self,
            task: Task,
            dispatch_func: Callable,
    ):
        """
        Данный метод дожидается добавления выполненной задачи (переменная `task`) из метода :py:meth:`Handler.update`
        в :py:attr:`EventLoop._result_task_queue`.

        Этот метод сделан потому что :py:attr:`EventLoop._result_task_queue` может быть переполнено
        и требуется `await` для ожидание, когда он станет свободным

        :param task: Task, созданный в :py:meth:`Handler.update`
        :param dispatch_func: Функция :py:meth:`Handler.dispatch` у класса, наследующегося от :py:class:`Handler`
        """
        await self._result_task_queue.put(
            (task, dispatch_func, self._task_queue)
        )

    @staticmethod
    def _restore_handler(dispatch_func: Callable, task_queue_: dict) -> None:
        handler = getattr(dispatch_func, "__self__", None)
        if isinstance(handler, Handler):
            handler.release(task_queue_)

    @staticmethod
    def _log_background_task_error(task: Task) -> None:
        if task.cancelled():
            return
        try:
            error = task.exception()
        except CancelledError:
            return
        if error is not None:
            project_error = to_project_exception(error, operation=Operation.RESULT_QUEUE)
            logger.exception(
                f"Не удалось передать результат в очередь [{project_error.code}].",
                project_error,
            )
