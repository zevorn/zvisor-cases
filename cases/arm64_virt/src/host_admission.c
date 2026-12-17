/* SPDX-License-Identifier: Apache-2.0 */

#include <errno.h>

#include <zephyr/init.h>
#include <zephyr/kernel.h>
#include <zephyr/ztest.h>
#include <zephyr/zvisor/zvisor.h>

static K_THREAD_STACK_DEFINE(service_stack, 2048);
static struct k_thread service;
static int pin_result = -EINPROGRESS;
static int service_cpu = -1;

static void record_cpu(void *a, void *b, void *c)
{
	ARG_UNUSED(a);
	ARG_UNUSED(b);
	ARG_UNUSED(c);
	service_cpu = arch_curr_cpu()->id;
}

static int prepare_service(void)
{
	k_tid_t tid = k_thread_create(&service, service_stack, K_THREAD_STACK_SIZEOF(service_stack),
				      record_cpu, NULL, NULL, NULL, K_PRIO_PREEMPT(1), 0,
				      K_FOREVER);

	pin_result = k_thread_cpu_pin(tid, 0);
	return pin_result;
}

/* Model a driver that creates its worker before ZVisor's SMP init hook. */
SYS_INIT(prepare_service, POST_KERNEL, CONFIG_KERNEL_INIT_PRIORITY_DEFAULT);

static void count_vm(const struct zvisor_vm *vm, void *arg)
{
	unsigned int *count = arg;

	ARG_UNUSED(vm);
	(*count)++;
}

ZTEST(host_admission, test_cpu0_service_and_vm_publication)
{
	unsigned int count = 0U;
	int status = zvisor_boot_status_get();
	int ret = zvisor_vm_foreach(count_vm, &count);

	zassert_ok(pin_result);
	zassert_equal(service_cpu, -1);
	if (IS_ENABLED(CONFIG_ZVISOR_CASE_HOST_CONFLICT)) {
		/* Even a dormant worker could later run on the Guest CPU. */
		zassert_equal(status, -EBUSY);
		zassert_equal(ret, -EBUSY);
		zassert_equal(count, 0U);
		zassert_is_null(zvisor_vm_get_by_id(0));
		zassert_equal(zvisor_host_cpu_mask_get(), 0U);
	} else {
		zassert_ok(status);
		zassert_ok(ret);
		zassert_equal(count, 1U);
		zassert_not_null(zvisor_vm_get_by_id(0));
		zassert_true(zvisor_host_cpu_mask_get() & BIT(0));
	}
	/* Success and rollback must both preserve application-owned affinity. */
	k_thread_start(&service);
	zassert_ok(k_thread_join(&service, K_SECONDS(1)));
	zassert_equal(service_cpu, 0);
}

ZTEST_SUITE(host_admission, NULL, NULL, NULL, NULL, NULL);
