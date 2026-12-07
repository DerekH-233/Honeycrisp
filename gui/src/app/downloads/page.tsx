'use client';

import { useEffect } from 'react';
import { useRouter } from 'next/navigation';

/** 旧地址：下载列表已经合并到首页。 */
export default function Redirect() {
  const router = useRouter();
  useEffect(() => { router.replace('/'); }, [router]);
  return null;
}
