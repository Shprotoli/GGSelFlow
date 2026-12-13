from asyncio import CancelledError, Future, Queue, Task, create_task, gather, get_running_loop, sleep
from typing import Callable

from ggselflow.enums import Operation
from ggselflow.exceptions import ProjectException
from ggselflow.settings import RESULT_QUEUE_SIZE, validate_delay
from ggselflow.api.calls import log_project_error
from ggselflow.handlers.handler import Handler
from ggselflow.logger.loggers import GLogger

logger = GLogger(__name__)


class EventLoop:
    def __init__(
            self,
            delay: float,
            events_subscribed: dict[str, Handler],
    ):
        """Опрос зарегистрированных обработчиков и передача результатов через ограниченную очередь."""
        validate_delay(delay)
        self._delay = delay
        self._result_task_queue = Queue(maxsize=RESULT_QUEUE_SIZE)
        self._handlers = events_subscribed
        # Сильные ссылки на задачи передачи результата в очередь: event loop хранит только слабые,
        # и ожидающая места в очереди задача могла быть собрана сборщиком мусора вместе с результатом
        self._background_tasks: set[Task] = set()

        self._polled: set[Handler] = set()
        self._failure: Future[None] | None = None

    def _fail(self, error: ProjectException) -> None:
        """Доставляет циклу только первое исключение текущего запуска."""
        if self._failure is not None and not self._failure.done():
            self._failure.set_exception(error)

    async def listen(self, *, raise_on_error: bool = False) -> None:
        self._failure = get_running_loop().create_future() if raise_on_error else None
        worker_task = create_task(self.worker())
        producer_task = create_task(self.producer())

        tasks: list[Future] = [worker_task, producer_task]
        if self._failure is not None:
            tasks.append(self._failure)
        try:
            await gather(*tasks)
        finally:
            self._failure = None
            for task in tasks:
                if not task.done():
                    task.cancel()
            await gather(*tasks, return_exceptions=True)
            await self._stop_polling()

    async def _stop_polling(self) -> None:
        """Снимает незавершённые опросы, освобождает очередь и восстанавливает реестр подписок."""
        # Пользовательские callback уже могли выполнить запись. Ими управляет приложение.
        polling = [handler._poll_task for handler in self._polled if handler._poll_task is not None]
        for task in polling:
            task.cancel()
        await gather(*polling, return_exceptions=True)
        # Done-callback завершившегося update мог поставить результат в очередь после остановки worker.
        transfers = list(self._background_tasks)
        for task in transfers:
            task.cancel()
        await gather(*transfers, return_exceptions=True)
        while not self._result_task_queue.empty():
            self._result_task_queue.get_nowait()
            self._result_task_queue.task_done()
        for handler in self._polled:
            handler._on_error = None
            handler.release(self._handlers)
        self._polled.clear()

    async def worker(self):
        """Передаёт результат в dispatch и возвращает обработчик в реестр при ошибке."""
        while True:
            task, dispatch_func, handlers = await self._result_task_queue.get()

            try:
                result = task.result()
            except CancelledError:
                logger.warning("Запрос обработчика был отменён.")
                self._restore_handler(dispatch_func, handlers)
            except Exception as error:
                failure = log_project_error(
                    logger,
                    "Не удалось получить событие",
                    error,
                    operation=Operation.EVENT_UPDATE,
                )
                self._fail(failure)
                self._restore_handler(dispatch_func, handlers)
            else:
                try:
                    dispatch_func(result, handlers)
                except Exception as error:
                    failure = log_project_error(
                        logger,
                        "Не удалось запустить обработку события",
                        error,
                        operation=Operation.EVENT_DISPATCH,
                    )
                    self._fail(failure)
                    self._restore_handler(dispatch_func, handlers)
            finally:
                self._result_task_queue.task_done()

    async def producer(self):
        """Временно удаляет свободные обработчики из реестра и запускает их update."""
        while True:
            for handler_title, handler in list(self._handlers.items()):
                if handler.is_running:
                    # Подписка добавлена во время итерации: обработчик вернётся в реестр после неё
                    continue

                logger.debug(
                    f"Обработка события `{handler_title}` <class: {handler.__class__.__name__} | call func: update>")

                self._handlers.pop(handler_title)
                self._polled.add(handler)
                handler._on_error = self._fail if self._failure is not None else None
                handler.update(self._done_callback)

            await sleep(self._delay)

    def _done_callback(
            self,
            task: Task,
            dispatch_func: Callable,
    ):
        """Удерживает задачу передачи результата до появления места в очереди."""
        put_task = create_task(self._put_result(task, dispatch_func))
        self._background_tasks.add(put_task)
        put_task.add_done_callback(self._background_tasks.discard)
        put_task.add_done_callback(self._log_background_task_error)

    async def _put_result(
            self,
            task: Task,
            dispatch_func: Callable,
    ):
        """Ждёт места в очереди и передаёт задачу, dispatch и общий реестр."""
        await self._result_task_queue.put(
            (task, dispatch_func, self._handlers)
        )

    @staticmethod
    def _restore_handler(dispatch_func: Callable, task_queue_: dict) -> None:
        handler = getattr(dispatch_func, "__self__", None)
        if isinstance(handler, Handler):
            handler.release(task_queue_)

    def _log_background_task_error(self, task: Task) -> None:
        if task.cancelled():
            return
        try:
            error = task.exception()
        except CancelledError:
            return
        if error is not None:
            failure = log_project_error(
                logger,
                "Не удалось передать результат в очередь",
                error,
                operation=Operation.RESULT_QUEUE,
            )
            self._fail(failure)
